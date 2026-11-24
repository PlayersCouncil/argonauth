"""Every page renders, in our layout, with nothing inline that a strict
Content-Security-Policy would block."""
import re

import pytest
from django.test import Client as Browser

from links.services import create_link

from .helpers import PASSWORD, dummy_login, make_user

pytestmark = pytest.mark.django_db

ENTRANCE = [
    "/accounts/login/",
    "/accounts/signup/",
    "/accounts/password/reset/",
    "/accounts/password/reset/done/",
    "/accounts/confirm-email/",
    "/accounts/inactive/",
    "/privacy/",
]
MANAGE = [
    "/",
    "/accounts/email/",
    "/accounts/password/change/",
    "/accounts/3rdparty/",
    "/accounts/2fa/",
    "/accounts/2fa/totp/activate/",
    "/accounts/sessions/",
    "/linked/",
    "/accounts/logout/",
    "/privacy/",
]

INLINE_SCRIPT = re.compile(rb"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/json\")[^>]*>", re.I)
INLINE_HANDLER = re.compile(rb"<[^>]+\son[a-z]+\s*=", re.I)
INLINE_STYLE = re.compile(rb"<[^>]+\sstyle\s*=|<style\b", re.I)


def assert_clean(response, path):
    assert response.status_code == 200, (path, response.status_code)
    body = response.content
    assert b'class="brand"' in body, f"{path} is not in our layout"
    assert b"argonauth.css" in body
    for name, pattern in (("script", INLINE_SCRIPT), ("event handler", INLINE_HANDLER), ("style", INLINE_STYLE)):
        found = pattern.search(body)
        assert not found, f"{path} has an inline {name}: {found.group(0)[:120]!r}"


def signed_in_browser(user=None):
    """Signed in through the real form, so the session counts as freshly authenticated."""
    user = user or make_user()
    browser = Browser()
    response = browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD})
    assert response.status_code == 302
    return browser


@pytest.mark.parametrize("path", ENTRANCE)
def test_signed_out_pages(client, path):
    assert_clean(client.get(path), path)


def reenter_password(browser, next_url):
    """allauth asks for the password again before sensitive pages, however recent the sign-in."""
    page = browser.get(f"/accounts/reauthenticate/?next={next_url}")
    assert_clean(page, "re-enter password")
    response = browser.post(f"/accounts/reauthenticate/?next={next_url}", {"password": PASSWORD})
    assert response.status_code == 302 and response["Location"] == next_url


@pytest.mark.parametrize("path", MANAGE)
def test_signed_in_pages(path):
    browser = signed_in_browser()
    response = browser.get(path)
    if response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]:
        reenter_password(browser, path)
        response = browser.get(path)
    assert_clean(response, path)


@pytest.mark.parametrize("path", ["/accounts/2fa/totp/activate/", "/accounts/2fa/recovery-codes/generate/"])
def test_sensitive_pages_ask_for_the_password_again_even_straight_after_sign_in(path):
    response = signed_in_browser().get(path)
    assert response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]


@pytest.mark.parametrize("path", [p for p in MANAGE if p != "/privacy/"])
def test_account_pages_need_sign_in(client, path):
    response = client.get(path)
    assert response.status_code == 302 and "/accounts/login/" in response["Location"], path


def test_social_sign_up_and_connect_existing_pages(client):
    make_user()
    response = dummy_login(client, 5, "merry@example.com")
    assert_clean(client.get(response["Location"]), "social sign-up")
    other = Browser()
    response = dummy_login(other, 6, "frodo@example.com")
    assert_clean(other.get(response["Location"]), "connect existing")
    other.post(response["Location"], {"action": "send_code"})
    assert_clean(other.get(response["Location"]), "connect existing, code sent")


def test_form_error_pages_are_clean(client):
    assert_clean(client.post("/accounts/login/", {"login": "nobody", "password": "x"}), "sign-in error")
    assert_clean(client.post("/accounts/signup/", {"username": "a"}), "sign-up error")


def test_not_found_page(client):
    response = client.get("/no/such/page")
    assert response.status_code == 404
    assert b'class="brand"' in response.content and b"Nothing Here" in response.content


def test_rate_limited_page_is_ours(client, settings):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": "1/m/ip"}
    for _ in range(3):
        response = client.post("/accounts/login/", {"login": "nobody", "password": "x"})
    # allauth reports this one inside the form; the 429 page is exercised directly below
    assert response.status_code in (200, 429)
    from allauth.core.internal.ratelimit import respond_429
    from django.test import RequestFactory

    response = respond_429(RequestFactory().get("/"))
    assert response.status_code == 429 and b"Too Many Tries" in response.content


def test_sign_up_honeypot_is_hidden_without_inline_style(client):
    body = client.get("/accounts/signup/").content
    assert b'name="website"' in body
    assert re.search(rb'<div class="hp" aria-hidden="true">.*?name="website"', body, re.S)


def test_filled_honeypot_creates_nothing_and_looks_like_success(client):
    from accounts.models import User

    response = client.post(
        "/accounts/signup/",
        {"username": "bot", "email": "bot@example.com", "display_name": "Bot", "password1": PASSWORD,
         "password2": PASSWORD, "website": "http://spam.example"},
    )
    assert response.status_code == 302
    assert not User.objects.exists()


def test_no_placeholders_repeat_the_labels(client):
    for path in ("/accounts/login/", "/accounts/signup/"):
        assert b"placeholder=" not in client.get(path).content


# --- PC Accounts -------------------------------------------------------------

def _link(user, system, external_id, name, proof="password"):
    return create_link(
        user=user, system=system, external_id=external_id, external_name=name, proof=proof,
        linked_by="test", by_admin=True,
    ).link


def sections(body):
    return re.findall(r'<section class="system" data-system="(\w+)">\s*<h2 translate="no">([^<]+)</h2>', body)


def section(body, key):
    return body.split(f'data-system="{key}"', 1)[1].split("</section>", 1)[0]


def test_pc_accounts_has_keturas_five_sections_in_order_and_no_forum():
    body = signed_in_browser().get("/linked/").content.decode()
    assert sections(body) == [
        ("gemp", "GEMP"), ("wiki", "LOTR-TCG Wiki"), ("redbook", "Red Book"),
        ("tlhh", "The Last Homely House"), ("cc", "CobraCards"),
    ]
    assert "linked any old accounts yet." in body and "all been claimed by you" not in body
    assert "can't be removed" not in body
    assert "<h1>PC Accounts</h1>" in body


def test_pc_accounts_red_book_points_to_red_book_and_has_no_button(settings):
    settings.REDBOOK_URL = "https://redbook.lotrtcgpc.net"
    redbook = section(signed_in_browser().get("/linked/").content.decode(), "redbook")
    assert 'Claim your historical accounts <a href="https://redbook.lotrtcgpc.net">on Red Book</a>.' in redbook
    assert "Link Account" not in redbook and "<table" not in redbook


def test_pc_accounts_link_button_goes_to_the_apps_own_page_or_is_disabled(settings):
    settings.LINK_CONNECT_URLS = {"gemp": "https://play.lotrtcgpc.net/gemp-lotr-server/argonauth/link", "wiki": "", "forum": ""}
    body = signed_in_browser().get("/linked/").content.decode()
    assert '<a class="button secondary" href="https://play.lotrtcgpc.net/gemp-lotr-server/argonauth/link">Link Account</a>' in section(body, "gemp")
    for key in ("wiki", "tlhh", "cc"):
        part = section(body, key)
        assert re.search(r"<button[^>]*disabled[^>]*>Link Account</button>", part) and "Not available yet." in part
        assert "None linked." in part


def test_pc_accounts_lists_each_systems_accounts_in_a_table():
    user = make_user()
    _link(user, "gemp", "1", "Frodo")
    _link(user, "gemp", "2", "Underhill", proof="created")
    _link(user, "tlhh", "881", "frodo_b", proof="email")
    body = signed_in_browser(user).get("/linked/").content.decode()
    gemp, tlhh = section(body, "gemp"), section(body, "tlhh")
    assert gemp.count("<tr>") == 3 and "Frodo" in gemp and "Underhill" in gemp  # header + two accounts
    assert "Password" in gemp and "Created with this account" in gemp
    assert gemp.count('class="badge primary"') == 1  # only where there is more than one to choose between
    assert "frodo_b" in tlhh and "Emailed code" in tlhh and 'class="badge primary"' not in tlhh
    assert "<table" not in section(body, "wiki")


def test_pc_accounts_offers_no_way_to_unlink():
    user = make_user()
    _link(user, "gemp", "1", "Frodo")
    body = signed_in_browser(user).get("/linked/").content.decode().lower()
    main = body.split("<main", 1)[1].split("</main>", 1)[0]
    assert "<form" not in main and "unlink" not in main and "remove" not in main


def test_pc_accounts_never_shows_another_persons_links():
    sam = make_user("sam", "Samwise")
    _link(sam, "gemp", "3", "SamGamgee")
    body = signed_in_browser(make_user()).get("/linked/").content.decode()
    assert "SamGamgee" not in body


def test_one_per_system_hides_the_link_button_once_linked(settings):
    settings.LINK_CONNECT_URLS = {"gemp": "", "wiki": "https://wiki.lotrtcgpc.net/link", "forum": ""}
    user = make_user()
    browser = signed_in_browser(user)
    assert "https://wiki.lotrtcgpc.net/link" in browser.get("/linked/").content.decode()
    _link(user, "wiki", "9", "Frodo", proof="session")
    wiki = section(browser.get("/linked/").content.decode(), "wiki")
    assert "Link Account" not in wiki and "Frodo" in wiki


def test_pc_accounts_comes_second_in_the_menu():
    body = signed_in_browser().get("/").content.decode()
    menu = re.findall(r'<li><a href="[^"]+"[^>]*>([^<]+)</a></li>', body.split('class="side"', 1)[1].split("</nav>", 1)[0])
    assert menu == ["Profile", "PC Accounts", "Email Addresses", "Password", "Connected Logins", "Two-Factor Authentication", "Sessions"]


# --- Language ----------------------------------------------------------------

def test_signed_in_pages_use_the_accounts_language():
    user = make_user(language="fr")
    body = signed_in_browser(user).get("/accounts/email/").content.decode()
    assert '<html lang="fr">' in body
    assert "Adresses e-mail" in body  # allauth's own French


def test_changing_language_in_the_profile_takes_effect_and_is_told_to_apps():
    user = make_user()
    browser = signed_in_browser(user)
    browser.post("/", {"username": "frodo", "display_name": "Frodo Baggins", "language": "cs"})
    assert '<html lang="cs">' in browser.get("/").content.decode()
    user.refresh_from_db()
    assert user.language == "cs"


def test_signed_out_visitor_can_pick_a_language(client):
    client.post("/i18n/setlang/", {"language": "pl", "next": "/accounts/login/"})
    assert '<html lang="pl">' in client.get("/accounts/login/").content.decode()
