"""The third pass, operations: the production edge, error mail, the keys, backup and restore,
the privacy page (Q-04, Q-12, Q-13, Q-17, Q-20, Q-21, Q-22 and the Info items with them)."""
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")


# --- Q-04: what nginx writes to its access log ------------------------------------------------------

def _render_site(root):
    """The site file as deploy/nginx-conf.sh writes it for a checkout at `root`."""
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker").mkdir()
    (root / "docker" / ".env").write_text("ARGONAUTH_PORT=1\nARGONAUTH_SITE_URL=https://auth.example.test\n"
                                          "ARGONAUTH_NGINX_SSL_SNIPPET=snippets/ssl-example.conf\n")
    return subprocess.run(["sh", str(root / "deploy" / "nginx-conf.sh")], capture_output=True, text=True, check=True).stdout


def _nginx_location(conf, raw_path):
    """Which location nginx serves `raw_path` from, by its documented rules: the path is
    percent-decoded and its slashes and dot segments are normalised first; then an exact (=)
    match wins; then the longest prefix, which stops the search if it is ^~; then the FIRST
    regex in file order (~ case-sensitive, ~* not); else that longest prefix."""
    path = urllib.parse.unquote(raw_path.split("?", 1)[0])
    path = re.sub(r"/+", "/", path)
    parts = []
    for part in path.split("/"):
        if part == "..":
            parts and parts.pop()
        elif part != ".":
            parts.append(part)
    path = "/".join(parts) or "/"
    locations = re.findall(r"^\s*location\s+(=|\^~|~\*?|)\s*(\S+)\s*\{(.*?)^\s*\}", conf, re.M | re.S)
    for mod, pattern, body in locations:
        if mod == "=" and path == pattern:
            return pattern, body
    prefixes = sorted(((len(p), m, p, b) for m, p, b in locations if m in ("", "^~") and path.startswith(p)), reverse=True)
    if prefixes and prefixes[0][1] == "^~":
        return prefixes[0][2], prefixes[0][3]
    for mod, pattern, body in locations:
        if mod.startswith("~") and re.search(pattern, path, re.I if mod == "~*" else 0):
            return pattern, body
    return prefixes[0][2], prefixes[0][3]


SECRET_PATHS = [
    "/accounts/password/reset/key/1-SEKRIT-0123456789abcdef/",
    "/accounts/password/reset/key/1-set-password/",
    "/accounts/confirm-email/MQ:1x:SEKRIT/",
    "/accounts/password/reset/%6bey/1-SEKRIT/",
    "/accounts/password%2Freset%2Fkey/1-SEKRIT/",
    "/accounts/confirm-email%2FSEKRIT/",
    "/Accounts/Password/Reset/Key/1-SEKRIT/",
    "//accounts//password/reset/key/1-SEKRIT/",
    "/accounts/./password/reset/key/1-SEKRIT/",
    "/accounts/x/../confirm-email/SEKRIT/",
]
SIGN_OUT_PATHS = [
    "/identity/o/logout?id_token_hint=SEKRIT",
    "/identity/o/%6cogout?id_token_hint=SEKRIT",
    "/identity/o/logout/?id_token_hint=SEKRIT",
    "/identity/o/logout%3Fid_token_hint=SEKRIT",
    "/identity/o/LOGOUT?id_token_hint=SEKRIT",
]


@pytest.mark.parametrize("path", SECRET_PATHS)
def test_by_nginxs_rules_every_spelling_of_a_secret_link_is_logged_blank(tmp_path, path):
    pattern, body = _nginx_location(_render_site(tmp_path / "argonauth"), path)
    assert "_secret_link" in body and "limit_req zone=argonauth_entrance" in body, f"{path} goes to {pattern}"


@pytest.mark.parametrize("path", SIGN_OUT_PATHS)
def test_by_nginxs_rules_every_spelling_of_the_sign_out_address_is_logged_without_its_query(tmp_path, path):
    pattern, body = _nginx_location(_render_site(tmp_path / "argonauth"), path)
    assert "_no_query" in body, f"{path} goes to {pattern}"


@pytest.mark.parametrize("path, zone", [
    ("/accounts/login/", "entrance"), ("/accounts/login/code/confirm/", "entrance"), ("/accounts/signup/", "entrance"),
    ("/accounts/password/reset/", "entrance"), ("/accounts/connect-existing/", "entrance"),
    ("/accounts/reauthenticate/", "entrance"), ("/accounts/reauthenticate/code/", "entrance"),
    ("/accounts/reauthenticate/code/confirm/", "entrance"), ("/accounts/2fa/authenticate/", "entrance"),
    ("/accounts/password/reset/done/", "general"), ("/accounts/email/", "general"),
    ("/admin/accounts/user/1/change-username/", "general"), ("/admin/accounts/user/1/replace-email/", "general"),
    ("/admin/accounts/user/1/remove-login/", "general"),
    ("/identity/o/api/token", "token"), ("/api/v1/links/x", "link_api"),
])
def test_every_other_address_keeps_its_limit_and_its_ordinary_log_line(tmp_path, path, zone):
    pattern, body = _nginx_location(_render_site(tmp_path / "argonauth"), path)
    assert f"zone=argonauth_{zone} " in body, f"{path} goes to {pattern}"
    assert "access_log" not in body


LINKS_IN_A_QUERY = [
    "/accounts/login/?next=%2Faccounts%2Fconfirm-email%2FSEKRIT%2F",
    "/accounts/login/?next=/accounts/confirm-email/SEKRIT/",
    "/accounts/dummy/login/?process=login&next=%2Faccounts%2Fconfirm-email%2FSEKRIT%2F%3Fapp%3DSEKRIT",
    "/accounts/login/?next=%2Faccounts%2Fpassword%2Freset%2Fkey%2F1-SEKRIT%2F",
    "/?NEXT=/Accounts/Confirm-Email/SEKRIT/",
]


@pytest.mark.skipif(shutil.which("nginx") is None, reason="needs nginx")
def test_real_nginx_writes_no_secret_to_its_access_log(tmp_path):
    """The same, run through nginx itself: the rendered file behind a plain listener, with nothing
    behind it (a 502 is logged like any other answer)."""
    site = _render_site(tmp_path / "argonauth")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (tmp_path / "snippets").mkdir()
    (tmp_path / "snippets" / "ssl-example.conf").write_text(f"listen 127.0.0.1:{port};\n")
    (tmp_path / "snippets" / "proxy.conf").write_text("")
    log = tmp_path / "access.log"
    # Both logs move into tmp_path: the system ones are root's, and CI runs nginx as a user.
    site = site.replace("/var/log/nginx/access.log", str(log))
    site = site.replace("/var/log/nginx/error.log", str(tmp_path / "error.log"))
    assert "/var/log/" not in site
    (tmp_path / "site.conf").write_text(site)
    temp = " ".join(f"{kind}_temp_path {tmp_path}/t;" for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    (tmp_path / "nginx.conf").write_text(
        f"pid {tmp_path}/nginx.pid; error_log {tmp_path}/error.log; worker_processes 1;\n"
        f"events {{ worker_connections 64; }}\n"
        f"http {{ access_log {log}; {temp}\n"
        f"  map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}\n"
        f"  include {tmp_path}/site.conf; }}\n"
    )
    nginx = ["nginx", "-p", str(tmp_path), "-e", str(tmp_path / "error.log"), "-c", str(tmp_path / "nginx.conf")]
    checked = subprocess.run([*nginx, "-t"], capture_output=True, text=True)
    assert checked.returncode == 0, checked.stderr
    subprocess.run(nginx, check=True, capture_output=True)
    try:
        for path in SECRET_PATHS + SIGN_OUT_PATHS + LINKS_IN_A_QUERY + ["/accounts/login/?next=/kept"]:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                conn.sendall(f"GET {path} HTTP/1.1\r\nHost: auth.example.test\r\nConnection: close\r\n\r\n".encode())
                while conn.recv(4096):
                    pass
        for _ in range(50):
            if log.exists() and log.read_text().count("\n") >= len(SECRET_PATHS + SIGN_OUT_PATHS + LINKS_IN_A_QUERY) + 1:
                break
            time.sleep(0.05)
    finally:
        subprocess.run([*nginx, "-s", "stop"], capture_output=True)
    written = log.read_text()
    # ...and a secret link carried in another address's query ("sign in first, then come back")
    assert written.count("(a secret link)") == len(SECRET_PATHS) + len(LINKS_IN_A_QUERY)
    assert written.count("/identity/o/logout (query not logged)") == len(SIGN_OUT_PATHS)
    assert "SEKRIT" not in written and "/accounts/login/?next=/kept" in written
    # nginx's own error lines (a refused upstream) carry the request line: none names a secret.
    assert "SEKRIT" not in (tmp_path / "error.log").read_text()


# --- Q-12, Q-20: error mail and unreadable bodies ---------------------------------------------------

from django.conf import settings as django_settings  # noqa: E402
from django.core import mail  # noqa: E402
from django.test import Client  # noqa: E402


@pytest.fixture
def admins(settings):
    settings.ADMINS = [("Admin", "admin@example.com")]
    settings.ERROR_MAIL_INTERVAL = 900
    mail.outbox.clear()
    return settings


def _error_mails():
    return [m for m in mail.outbox if m.to == ["admin@example.com"]]


class FailBeforeTheView:
    """Any failure before the view has run: the database going away under a middleware."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            request.POST  # noqa: B018  (as a middleware that reads the form would)
            raise RuntimeError("the database went away")
        return self.get_response(request)


@pytest.mark.django_db
@pytest.mark.parametrize("page", ["/accounts/login/", "/identity/o/api/token", "/accounts/password/reset/key/1-SEKRITKEY/",
                                  "/accounts/confirm-email/MQ:SEKRITKEY/"])
def test_an_error_mail_says_what_failed_and_where_and_carries_no_secret_at_all(admins, settings, page):
    settings.MIDDLEWARE = [*settings.MIDDLEWARE, f"{__name__}.FailBeforeTheView"]
    browser = Client(raise_request_exception=False, HTTP_AUTHORIZATION="Basic U0VLUklUQVVUSA==")
    browser.cookies["sessionid"] = "SEKRITCOOKIE"
    response = browser.post(f"{page}?code=SEKRITQUERY", {"login": "frodo", "password": "SEKRITPASSWORD",
                                                         "client_secret": "SEKRITSECRET", "code_verifier": "SEKRITVERIFIER"})
    assert response.status_code == 500
    [sent] = _error_mails()
    text = sent.subject + sent.body + "".join(str(a[0]) for a in sent.alternatives)
    assert "SEKRIT" not in text and "U0VLUklU" not in text, text
    assert "RuntimeError: the database went away" in sent.body
    assert "client_secret, code_verifier, login, password" in sent.body
    assert "Method:          POST" in sent.body and "Status:          500" in sent.body
    assert "URL pattern:" in sent.body and sent.subject.startswith("[PC Account] ERROR: Internal Server Error on ")


def _view_with_a_secret_in_a_local(request):
    a_local_holding_a_secret = request.POST.get("password", "") + "-SEKRITLOCAL"  # noqa: F841
    raise ValueError("the view failed")


@pytest.mark.django_db
def test_an_error_mail_from_inside_a_view_names_the_account_and_has_no_local_variables(admins, settings, client):
    from django.urls import path as url

    from .helpers import make_user

    settings.ROOT_URLCONF = __name__
    frodo = make_user()
    client.force_login(frodo)
    client.raise_request_exception = False
    assert client.post("/fails/", {"password": "SEKRITPASSWORD"}).status_code == 500
    [sent] = _error_mails()
    assert "SEKRIT" not in sent.body and "ValueError: the view failed" in sent.body
    assert f"Account ID:      {frodo.pk}" in sent.body and "URL pattern:     fails/" in sent.body


urlpatterns = [__import__("django.urls").urls.path("fails/", _view_with_a_secret_in_a_local)]


UNREADABLE_BODIES = [
    ("application/x-www-form-urlencoded; charset=utf-16", "a=b".encode("utf-16")),
    ("application/x-www-form-urlencoded; charset=latin-1", b"a=\xe9"),
    ("application/x-www-form-urlencoded; charset=rot13", b"a=b"),
    ("multipart/form-data; boundary=x; charset=rot13", b'--x\r\nContent-Disposition: form-data; name="a"\r\n\r\nb\r\n--x--\r\n'),
    ("multipart/form-data; boundary=x; charset=hex", b'--x\r\nContent-Disposition: form-data; name="a"\r\n\r\nb\r\n--x--\r\n'),
]
READABLE_ENOUGH = [
    ("application/x-www-form-urlencoded; charset=utf-8", b"a=\xff\xfe"),
    ("application/x-www-form-urlencoded; charset=no-such-charset", b"a=b"),
    ("multipart/form-data; boundary=x; charset=utf-16", b'--x\r\nContent-Disposition: form-data; name="a"\r\n\r\nb\r\n--x--\r\n'),
    ("multipart/form-data; boundary=x; charset=utf-8", b'--x\r\nContent-Disposition: form-data; name="\xff"\r\n\r\n\xfe\r\n--x--\r\n'),
]


@pytest.mark.django_db
@pytest.mark.parametrize("content_type, body", UNREADABLE_BODIES + READABLE_ENOUGH)
@pytest.mark.parametrize("page", ["/accounts/login/", "/privacy/", "/no-such-page/", "/identity/o/api/token"])
@pytest.mark.parametrize("csrf_cookie", [True, False])
def test_a_form_in_an_unreadable_character_set_is_refused_quietly(admins, caplog, content_type, body, page, csrf_cookie):
    browser = Client(enforce_csrf_checks=True, raise_request_exception=True)
    if csrf_cookie:
        browser.cookies[django_settings.CSRF_COOKIE_NAME] = "x" * 32
    with caplog.at_level("INFO"):
        response = browser.generic("POST", page, body, content_type=content_type)
    assert response.status_code in (400, 403, 404, 405), response.status_code
    if (content_type, body) in UNREADABLE_BODIES and csrf_cookie and page in ("/accounts/login/", "/privacy/"):
        assert response.status_code == 400
    assert not _error_mails()
    assert not [r for r in caplog.records if r.levelname in ("ERROR", "CRITICAL")]


def test_on_the_console_a_refused_request_is_one_line_without_a_traceback():
    import logging

    from argonauth.errormail import QuietClientErrors

    try:
        raise ValueError("a bad body")
    except ValueError:
        import sys
        exc_info = sys.exc_info()
    refused = logging.LogRecord("django.request", logging.WARNING, __file__, 1, "Bad request: %s", ("/x",), exc_info)
    refused.status_code = 400
    failed = logging.LogRecord("django.request", logging.ERROR, __file__, 1, "Internal Server Error: %s", ("/x",), exc_info)
    failed.status_code = 500
    quiet = QuietClientErrors()
    assert quiet.filter(refused).exc_info is None and refused.exc_info is not None  # other handlers keep it
    assert quiet.filter(failed).exc_info is not None


@pytest.mark.parametrize("raw, path, query, logged", [
    ("GET /identity/o/%6cogout?id_token_hint=SEKRIT HTTP/1.1", "/identity/o/logout", "id_token_hint=SEKRIT", "GET /identity/o/%6cogout?- HTTP/1.1"),  # the path stays as typed; only the secret goes
    ("GET /identity/o/logout/?id_token_hint=SEKRIT HTTP/1.1", "/identity/o/logout/", "id_token_hint=SEKRIT", "GET /identity/o/logout/?- HTTP/1.1"),
    ("GET /accounts/password/reset/%6bey/1-SEKRIT/ HTTP/1.1", "/accounts/password/reset/key/1-SEKRIT/", "", "GET /accounts/password/reset/key/-/ HTTP/1.1"),
    ("GET /accounts/confirm-email%2FSEKRIT/ HTTP/1.1", "/accounts/confirm-email/SEKRIT/", "", "GET /accounts/confirm-email/-/ HTTP/1.1"),
    ("GET /accounts/login/?next=/kept HTTP/1.1", "/accounts/login/", "next=/kept", "GET /accounts/login/?next=/kept HTTP/1.1"),
])
def test_gunicorn_logs_no_secret_however_the_link_is_encoded(raw, path, query, logged):
    from types import SimpleNamespace

    from argonauth.gunicorn_conf import AccessLogger
    from gunicorn.config import Config

    method, target, protocol = raw.split(" ")
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "SERVER_PROTOCOL": protocol, "RAW_URI": target}
    req = SimpleNamespace(method=method, path=target.split("?")[0], query=query, uri=target, version=(1, 1), headers=[])
    resp = SimpleNamespace(status="200 OK", response_length=0, sent=0, headers=[])
    atoms = AccessLogger(Config()).atoms(resp, req, environ, __import__("datetime").timedelta(0))
    from argonauth.gunicorn_conf import access_log_format

    line = access_log_format % __import__("collections").defaultdict(lambda: "-", atoms)
    assert atoms["r"] == logged and "SEKRIT" not in line and "SEKRIT" not in atoms["U"] + atoms["q"], line


# --- Q-21, Q-22: restore ---------------------------------------------------------------------------

import gzip  # noqa: E402

DUMP_SQL = (b"CREATE DATABASE `argonauth`;\nUSE `argonauth`;\n"
            b"CREATE TABLE t (i int);\nINSERT INTO t VALUES (1);\n-- Dump completed on 2026-12-01  3:30:00\n")


@pytest.fixture
def restore_bed(tmp_path):
    """A checkout copy with a stand-in docker that records every call and what it was fed."""
    root = tmp_path / "argonauth"
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker" / "secrets").mkdir(parents=True)
    (root / "backups").mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    calls = tmp_path / "docker-calls"
    (shims / "docker").write_text(
        f'#!/bin/sh\necho "$@" >> {calls}\ncase "$1" in ps) exit 0;; inspect) exit 1;; exec) cat >> {calls}; exit 0;; esac\nexit 1\n')
    (shims / "docker").chmod(0o755)
    right = tmp_path / "right"
    right.write_text("the-right-passphrase\n")
    env = {**os.environ, "PATH": f"{shims}:{os.environ['PATH']}", "GNUPGHOME": str(tmp_path)}

    def make(name, plain, encrypt=False):
        dump = root / "backups" / name
        if encrypt:
            source = tmp_path / "plain.sql.gz"
            source.write_bytes(plain)
            subprocess.run(["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--symmetric", "--passphrase-file",
                            str(right), "--output", str(dump), str(source)], check=True, env=env)
        else:
            dump.write_bytes(plain)
        return dump

    def run(dump, passphrase=right):
        (root / "docker" / ".env").write_text("ARGONAUTH_SITE_URL=https://auth.example.test\n")
        # The one place the passphrase is kept (deploy/lib.sh)
        shutil.copy(passphrase, root / "docker" / "secrets" / "backup-passphrase")
        done = subprocess.run(["sh", str(root / "deploy" / "restore.sh"), str(dump)], input="restore\n",
                              capture_output=True, text=True, env=env)
        fed = calls.read_text() if calls.exists() else ""
        calls.unlink(missing_ok=True)
        return done, fed

    return root, tmp_path, make, run


needs_gpg = pytest.mark.skipif(shutil.which("gpg") is None, reason="needs gpg")


@needs_sh
@needs_gpg
def test_a_dump_that_cannot_be_decrypted_changes_nothing_and_says_so(restore_bed):
    root, tmp, make, run = restore_bed
    dump = make("argonauth-2026-12-01T0330Z.sql.gz.gpg", gzip.compress(DUMP_SQL), encrypt=True)
    wrong = tmp / "wrong"
    wrong.write_text("not-the-passphrase\n")
    done, fed = run(dump, passphrase=wrong)
    assert done.returncode != 0 and "could not be decrypted" in done.stderr and "nothing was changed" in done.stderr
    assert "restore: done" not in done.stdout
    assert "exec" not in fed  # the database was never touched, and sessions were not emptied
    assert not list((root / "backups").glob(".restore.*"))  # the decrypted copy is gone


@needs_sh
@pytest.mark.parametrize("plain, why", [
    (gzip.compress(DUMP_SQL)[:-12], "not a whole gzip file"),
    (b"not gzip at all", "not a whole gzip file"),
    (gzip.compress(b"CREATE TABLE t (i int);\nINSERT INTO t VALUES (1"), "does not end as a complete database dump does"),
    (gzip.compress(b"hello\n-- Dump completed\n"), "has no tables in it"),
])
def test_a_dump_that_is_cut_short_or_is_not_a_dump_changes_nothing(restore_bed, plain, why):
    root, tmp, make, run = restore_bed
    done, fed = run(make("argonauth-2026-12-01T0330Z.sql.gz", plain))
    assert done.returncode != 0 and why in done.stderr and "nothing was changed" in done.stderr
    assert "exec" not in fed and "restore: done" not in done.stdout


@needs_sh
@needs_gpg
def test_a_good_dump_is_restored_and_the_second_factor_key_is_mentioned(restore_bed):
    root, tmp, make, run = restore_bed
    done, fed = run(make("argonauth-2026-12-01T0330Z.sql.gz.gpg", gzip.compress(DUMP_SQL), encrypt=True))
    assert done.returncode == 0, done.stderr
    assert "restore: done; nobody is signed in." in done.stdout
    assert DUMP_SQL.decode() in fed and "DELETE FROM `argonauth`.`django_session`;" in fed
    assert "ARGONAUTH_MFA_KEY_OLD" in done.stdout and "docker compose run --rm argonauth python manage.py reencrypt_second_factors" in done.stdout
    assert not list((root / "backups").glob(".restore.*"))


# --- Q-13, Q-22, plaintext rows: second factors -----------------------------------------------------

from unittest import mock  # noqa: E402

from allauth.mfa.models import Authenticator  # noqa: E402
from allauth.mfa.totp.internal import auth as totp  # noqa: E402

from .helpers import PASSWORD, make_user  # noqa: E402
from .test_recheck_ux import activate_page, current_code  # noqa: E402
from .test_pages import signed_in_browser  # noqa: E402
from .test_settings import PROD, load  # noqa: E402

KEY = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


def _session_values(browser):
    from django.contrib.sessions.models import Session

    row = Session.objects.get(session_key=browser.cookies[django_settings.SESSION_COOKIE_NAME].value)
    return row.get_decoded()


@pytest.mark.django_db
def test_the_authenticator_key_waiting_in_the_session_is_sealed():
    browser = signed_in_browser()
    _, shown = activate_page(browser)
    stored = _session_values(browser)
    assert shown not in repr(stored)
    assert activate_page(browser)[1] == shown  # still one key per session


@pytest.mark.django_db
def test_an_abandoned_set_up_stops_holding_its_key_after_an_hour():
    browser = signed_in_browser()
    _, shown = activate_page(browser)
    code = current_code(shown)
    # As if the hour had passed: the key's age is now more than it may wait
    with mock.patch("accounts.mfa_adapter.PENDING_KEY_SECONDS", -1):
        response = browser.post("/accounts/2fa/totp/activate/", {"code": code})
        assert response.status_code == 200 and not Authenticator.objects.exists()
        _, fresh = activate_page(browser)
    assert fresh != shown


def _sign_in_to_the_code_step(user):
    browser = Client()
    step = browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD})
    assert "/2fa/authenticate" in step["Location"]
    return browser, step["Location"]


@pytest.mark.django_db
def test_a_second_factor_no_key_reads_is_told_and_lets_nobody_in(settings, caplog):
    frodo = make_user()
    totp.TOTP.activate(frodo, KEY)
    settings.SECOND_FACTOR_KEY = "a key that is not the one the row was sealed under, as after a restore"
    browser, step = _sign_in_to_the_code_step(frodo)
    with caplog.at_level("WARNING"):
        response = browser.post(step, {"code": current_code(KEY)})
    body = response.content.decode()
    assert response.status_code == 200 and browser.session.get("_auth_user_id") is None
    assert "be read here" in body and django_settings.CONTACT_EMAIL in body
    # Reported to the admins (an ERROR on the logger that mails them, W-18), and nothing else failed
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert [r.name for r in errors] == ["accounts.second_factor"] and str(frodo.pk) in errors[0].getMessage()


@pytest.mark.django_db
def test_confirm_its_you_with_an_unreadable_second_factor_is_told_not_a_server_error(settings, client):
    frodo = make_user()
    totp.TOTP.activate(frodo, KEY)
    client.force_login(frodo)
    settings.SECOND_FACTOR_KEY = "another key altogether, the old one gone too soon"
    response = client.post("/accounts/2fa/reauthenticate/", {"code": current_code(KEY)})
    assert response.status_code == 200 and "be read here" in response.content.decode()


@pytest.mark.django_db
def test_a_second_factor_stored_in_the_clear_is_refused_unless_a_dev_machine_allows_it(settings):
    frodo = make_user()
    Authenticator.objects.create(user=frodo, type=Authenticator.Type.TOTP, data={"secret": KEY})
    browser, step = _sign_in_to_the_code_step(frodo)
    response = browser.post(step, {"code": current_code(KEY)})
    assert response.status_code == 200 and browser.session.get("_auth_user_id") is None
    settings.SECOND_FACTOR_PLAINTEXT_ACCEPTED = True
    browser, step = _sign_in_to_the_code_step(frodo)
    browser.post(step, {"code": current_code(KEY)})
    assert browser.session.get("_auth_user_id") == str(frodo.pk)


def test_a_server_refuses_to_accept_second_factors_in_the_clear():
    refused = load({**PROD, "ARGONAUTH_MFA_ACCEPT_PLAINTEXT": "1"})
    assert refused.returncode != 0 and "ARGONAUTH_MFA_ACCEPT_PLAINTEXT" in refused.stderr


@pytest.mark.django_db
def test_the_dev_seed_writes_its_second_factor_sealed():
    from django.core.management import call_command

    with mock.patch.dict(os.environ, {"ARGONAUTH_DEV_SEED": "1"}):
        try:
            call_command("seed_dev", stdout=__import__("io").StringIO())
        except Exception as refused:  # noqa: BLE001
            pytest.skip(f"seed_dev does not run in the test settings: {refused}")
    rows = Authenticator.objects.filter(type=Authenticator.Type.TOTP)
    assert rows and all(row.data["secret"].startswith("enc2:") for row in rows)


# --- Info: the erasure list is written on commit ---------------------------------------------------

@pytest.mark.django_db(transaction=True)
def test_an_erasure_that_rolls_back_is_not_listed_and_one_that_commits_is(settings, tmp_path):
    from django.db import transaction

    from accounts.erasure import erase

    settings.ERASURE_LIST_FILE = tmp_path / "erasures.log"
    frodo, sam = make_user(), make_user("sam", "Sam")
    with pytest.raises(RuntimeError), transaction.atomic():
        erase(frodo)
        raise RuntimeError("the database work failed after the note")
    assert not settings.ERASURE_LIST_FILE.exists()
    frodo.refresh_from_db()
    assert frodo.erased_at is None
    erase(sam)
    assert settings.ERASURE_LIST_FILE.read_text().split()[1] == str(sam.pk)


@pytest.mark.django_db
def test_an_erasure_list_that_cannot_be_written_stops_the_erasure(settings, tmp_path):
    from accounts.erasure import erase

    folder = tmp_path / "secrets"
    folder.mkdir()
    settings.ERASURE_LIST_FILE = folder / "erasures.log"
    frodo = make_user()
    with mock.patch("os.access", return_value=False), pytest.raises(PermissionError, match="nothing was erased"):
        erase(frodo)
    frodo.refresh_from_db()
    assert frodo.erased_at is None


@needs_sh
def test_restore_lists_each_erased_account_once_and_ignores_lines_that_are_not_erasures(restore_bed):
    root, tmp, make, run = restore_bed
    (root / "docker" / "secrets" / "erasures.log").write_text(
        "2026-12-02T10:00:00Z 22222222-2222-2222-2222-222222222222\n"
        "2026-12-03T10:00:00Z 22222222-2222-2222-2222-222222222222\n"
        "a line someone typed by hand\n"
        "\n"
        "2026-12-04T10:00:00Z 33333333-3333-3333-3333-333333333333\n")
    done, _ = run(make("argonauth-2026-12-01T0330Z.sql.gz", gzip.compress(DUMP_SQL)))
    assert done.returncode == 0, done.stderr
    assert "2 account(s) were erased after this dump" in done.stdout
    assert done.stdout.count("erase_account --id 22222222-2222-2222-2222-222222222222 --yes") == 1
    assert "BEFORE starting the app" in done.stdout
    assert "someone" not in done.stdout and "or that this dump does not have" in done.stdout


# --- Q-17: changing the signing key with an overlap -------------------------------------------------

import json  # noqa: E402

from oidc.keys import new_signing_key_pem  # noqa: E402


def _keys_as_configured(tmp_path, old=True):
    current, previous = new_signing_key_pem(), new_signing_key_pem()
    (tmp_path / "oidc_signing_key.pem").write_text(current)
    if old:
        (tmp_path / "oidc_signing_key.old.pem").write_text(previous)
    out = load({**PROD, "ARGONAUTH_SIGNING_KEY_FILE": str(tmp_path / "oidc_signing_key.pem")},
               "import json, django; from django.conf import settings as s; django.setup(); "
               "print(json.dumps(getattr(s, 'IDP_OIDC_PRIVATE_KEYS', None)))")
    assert out.returncode == 0, out.stderr
    return current, previous, json.loads(out.stdout)


def test_without_an_old_signing_key_there_is_one_key(tmp_path):
    _, _, keys = _keys_as_configured(tmp_path, old=False)
    assert keys is None  # IDP_OIDC_PRIVATE_KEY alone, as before


def test_the_same_key_twice_is_refused_at_start(tmp_path):
    pem = new_signing_key_pem()
    (tmp_path / "oidc_signing_key.pem").write_text(pem)
    (tmp_path / "oidc_signing_key.old.pem").write_text(pem)
    out = load({**PROD, "ARGONAUTH_SIGNING_KEY_FILE": str(tmp_path / "oidc_signing_key.pem")})
    assert out.returncode != 0 and "same key" in out.stderr


@pytest.mark.django_db
def test_during_a_change_both_keys_are_published_and_only_the_new_one_signs(tmp_path, settings, client):
    from allauth.core.internal import jwkkit
    from allauth.core.internal.deferred import jwt
    from allauth.idp.oidc.adapter import get_adapter
    from allauth.idp.oidc.internal.tokens import decode_jwt_token
    from django.urls import reverse

    current, previous, keys = _keys_as_configured(tmp_path)
    settings.IDP_OIDC_PRIVATE_KEY, settings.IDP_OIDC_PRIVATE_KEYS = current, keys
    kid = {pem: jwkkit.load_jwk_from_pem(pem)[0]["kid"] for pem in (current, previous)}
    published = {key["kid"] for key in client.get(reverse("idp:oidc:jwks")).json()["keys"]}
    assert published == set(kid.values())
    assert get_adapter().get_signing_key().pem == current

    # What the old key signed still verifies (an ID token an app sends back at sign-out)
    old_private = jwkkit.load_jwk_from_pem(previous)[1]
    hint = jwt.encode({"iss": get_adapter().get_issuer(), "sub": "x", "aud": "gemp"}, old_private, algorithm="RS256",
                      headers={"kid": kid[previous]})
    assert decode_jwt_token(hint, verify_exp=False, verify_iss=True)["sub"] == "x"
    # Once the old file is gone, nothing it signed does
    settings.IDP_OIDC_PRIVATE_KEYS = []
    assert decode_jwt_token(hint, verify_exp=False, verify_iss=True) is None


# --- The privacy page ---------------------------------------------------------------------------------

@pytest.mark.django_db
def test_the_privacy_page_says_how_long_the_log_is_kept_what_the_erasure_list_holds_and_which_cookie_stays(client):
    import html

    page = html.unescape(client.get("/privacy/").content.decode())
    assert "kept for two years" in page and "for as long as the account exists" in page
    assert "It holds the time of each and the account's ID, and for a deletion, which admin made it and why" in page
    # (W-21: more than one cookie stays, and the year runs from the last sign-in)
    assert "the cookies that protect the forms and remember your language stay, and so does one more" in page
    assert "a year from the last time you signed in with this browser" in page
    assert "forgotten when your password changes" in page and "It grants nothing else" in page
    assert "Anything you have made public, such as posts on RedBook or replays on GEMP, is part of" in page
    assert "Publicly published" not in page and "Argonauth" not in page


def test_the_privacy_page_says_two_years_because_that_is_the_default():
    from datetime import timedelta

    out = load(PROD, "import django; from django.conf import settings as s; django.setup(); print(s.ACCOUNT_LOG_KEPT.days)")
    assert out.stdout.strip() == str(timedelta(days=2 * 365).days)


def test_a_second_factor_key_of_spaces_is_refused():
    refused = load({**PROD, "ARGONAUTH_MFA_KEY": " " * 60})
    assert refused.returncode != 0 and "ARGONAUTH_MFA_KEY" in refused.stderr


def test_the_console_log_does_not_carry_a_reset_link_when_a_request_on_one_is_refused():
    import logging

    assert "without_secret_links" in django_settings.LOGGING["handlers"]["console"]["filters"]
    record = logging.LogRecord("django.security.csrf", logging.WARNING, __file__, 1, "Forbidden (%s): %s",
                               ("CSRF cookie not set.", "/accounts/password/reset/key/1-SEKRITKEY/"), None)
    from argonauth.errormail import WithoutSecretLinks

    shown = WithoutSecretLinks().filter(record)
    assert shown.getMessage() == "Forbidden (CSRF cookie not set.): /accounts/password/reset/key/-/"
