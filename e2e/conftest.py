"""Browser tests, run against the local Docker stack (docker/.env from
.env.local.example: seeded people, the Dummy provider, Mailpit).

    cd docker && docker compose up --build          (leave running)
    python -m playwright install chromium           (once)
    python -m pytest e2e

Each test makes its own person with a random name, so the suite can be run
again and again against the same database.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

BASE = os.environ.get("ARGONAUTH_E2E_URL", "http://localhost:1630").rstrip("/")
MAILPIT = os.environ.get("ARGONAUTH_E2E_MAILPIT", "http://localhost:1631").rstrip("/")
CLIENT_PORT = 1632
SEED_PASSWORD = "argonauth-dev-password"
PASSWORD = "a long enough passphrase 42"

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy: it is all localhost


@pytest.fixture(scope="session")
def base_url():
    try:
        _opener.open(BASE + "/accounts/login/", timeout=5)
    except Exception as e:  # noqa: BLE001
        pytest.exit(f"Argonauth is not answering at {BASE} ({e}). Start the local stack first: see e2e/conftest.py.")
    return BASE


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args, "viewport": {"width": 1280, "height": 900}}


# --- Mail (Mailpit's API) ------------------------------------------------------

class Mail:
    def _get(self, path):
        with _opener.open(MAILPIT + path, timeout=10) as r:
            return json.load(r)

    def latest(self, to, subject_contains="", timeout=10, subject=None):
        """The newest message to `to`, as text. Waits for it to arrive.
        `subject` is the exact subject, without the "[Argonauth] " prefix."""
        query = urllib.parse.quote(f'to:"{to}"')
        deadline = time.time() + timeout
        while time.time() < deadline:
            for summary in self._get(f"/api/v1/search?query={query}")["messages"]:
                if subject is not None and summary["Subject"] != f"[Argonauth] {subject}":
                    continue
                if subject_contains.lower() in summary["Subject"].lower():
                    message = self._get(f"/api/v1/message/{summary['ID']}")
                    return message["Subject"], message["Text"]
            time.sleep(0.3)
        raise AssertionError(f"no email to {to} with subject {subject or subject_contains!r}")

    def count(self, to):
        return self._get(f"/api/v1/search?query={urllib.parse.quote(f'to:{chr(34)}{to}{chr(34)}')}")["messages_count"]

    def link(self, to, pattern, subject_contains="", subject=None):
        _, text = self.latest(to, subject_contains, subject=subject)
        found = re.search(pattern, text)
        assert found, text
        return found.group(0)


@pytest.fixture(scope="session")
def mail():
    return Mail()


# --- People --------------------------------------------------------------------

class Person:
    def __init__(self):
        tag = secrets.token_hex(4)
        self.username = f"e2e_{tag}"
        self.email = f"e2e_{tag}@example.com"
        self.display_name = f"Tester {tag}"
        self.password = PASSWORD


@pytest.fixture
def person():
    return Person()


def submit(page: Page):
    """Press the main form's button (the top bar has a language button of its own)."""
    page.locator("main form button[type=submit]").first.click()


def sign_up(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/signup/")
    page.fill("#id_username", person.username)
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)
    time.sleep(2.2)  # sign-up refuses forms sent faster than a person could fill them
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")
    page.goto(mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+"))
    submit(page)  # "Confirm"


def sign_out(page: Page, base_url):
    """Through the page, as a person would. (Clearing cookies instead is racy:
    a late response for a stylesheet can put the session cookie straight back.)"""
    page.goto(base_url + "/accounts/logout/")
    if "/accounts/logout/" in page.url:
        submit(page)
    expect(page).to_have_url(re.compile(r"/accounts/login/"))


def sign_in(page: Page, base_url, login, password):
    page.goto(base_url + "/accounts/login/")
    page.fill("#id_login", login)
    page.fill("#id_password", password)
    submit(page)


@pytest.fixture
def member(page: Page, base_url, person, mail):
    """A freshly signed-up, verified, signed-in person, and their page."""
    sign_up(page, base_url, person, mail)
    sign_in(page, base_url, person.username, person.password)
    expect(page.locator("h1")).to_have_text("Profile")
    return person


def reenter_password(page: Page, password=PASSWORD):
    """Sensitive pages ask for the password again, however recent the sign-in."""
    if "/accounts/reauthenticate/" in page.url:
        page.fill("#id_password", password)
        submit(page)


def dummy_sign_in(page: Page, uid, email, verified=True):
    """Fill in the pretend provider's username-and-password form (after its button has been pressed).

    The page offers only those two fields. The provider's ID for the account, and an
    address it does not vouch for, are test-only form values added here by hand.
    """
    expect(page).to_have_url(re.compile(r"/accounts/dummy/authenticate/"))
    page.fill("#id_username", email)
    page.fill("#id_password", "anything at all")
    page.evaluate(
        """([uid, verified]) => {
            const form = document.querySelector("main form");
            const add = (name, value) => { const i = document.createElement("input"); i.type = "hidden"; i.name = name; i.value = value; form.append(i); };
            add("id", uid);
            if (!verified) add("unverified", "1");
        }""",
        [str(uid), verified],
    )
    page.locator("main form button[type=submit]").first.click()


def confirm_dialog(page: Page, accept=True):
    """Answer the site's own "are you sure?" dialog. A browser dialog appearing instead fails the test."""
    dialog = page.locator("#confirm-dialog")
    expect(dialog).to_be_visible()
    dialog.locator("[data-confirm-yes]" if accept else "[data-confirm-no]").click()
    expect(dialog).to_be_hidden()


def new_uid():
    return secrets.randbelow(10**9) + 1000


# --- Two-factor ------------------------------------------------------------------

def totp(secret, at=None):
    """The current 6-digit code for a base32 secret (RFC 6238)."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    counter = int((at or time.time()) // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10**6:06d}"


# --- The reference client, as a real app ------------------------------------------

@pytest.fixture(scope="session")
def reference_client(base_url):
    script = Path(__file__).resolve().parent.parent / "client" / "reference_client.py"
    process = subprocess.Popen(
        [sys.executable, str(script), "--issuer", base_url, "--port", str(CLIENT_PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    url = f"http://localhost:{CLIENT_PORT}"
    for _ in range(50):
        try:
            _opener.open(url, timeout=1)
            break
        except Exception:  # noqa: BLE001
            time.sleep(0.1)
    yield url
    process.terminate()


# --- Every page ----------------------------------------------------------------

@pytest.fixture(autouse=True)
def no_console_errors(page: Page):
    """A page that logs an error (a blocked script, a missing file) fails its test."""
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    # The site asks its questions in its own dialog. A native confirm() or alert() is a fault.
    page.on("dialog", lambda d: (errors.append(f"native browser {d.type}: {d.message}"), d.dismiss()))
    yield
    # A deliberately failed form post is a 4xx the browser reports; those are not page faults
    real = [e for e in errors if "status of 4" not in e]
    assert not real, real
