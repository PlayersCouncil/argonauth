"""The re-check of 2026-11-24, operations: retiring a leaked key (S-06), error mail (S-07), the
cache (S-08), restore and erasure (S-15, R-33), backup retention (R-06), the account log
(R-38), first paint (S-17) and CI (E-13)."""
import base64
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.http import HttpResponse
from django.test import Client
from django.urls import path
from django.utils import timezone

from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.mfa.models import Authenticator
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal import auth as totp

from .helpers import PASSWORD, make_user
from .test_settings import PROD, load

pytestmark = pytest.mark.django_db
REPO = Path(__file__).resolve().parent.parent
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")


def _code(secret):
    return totp.format_hotp_value(totp.hotp_value(secret, next(totp.yield_hotp_counters_from_time())))


def _signs_in_with_code(user, secret):
    browser = Client()
    step = browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD})
    assert "/2fa/authenticate" in step["Location"]
    browser.post(step["Location"], {"code": _code(secret)})
    return browser.session.get("_auth_user_id") == str(user.pk)


def _fernet_from(label, key):
    from cryptography.fernet import Fernet

    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"{label}\0{key}".encode()).digest()))


def _readable_with(fernet, stored):
    try:
        fernet.decrypt(stored.split(":", 1)[1].encode())
        return True
    except Exception:  # noqa: BLE001
        return False


# --- S-06: a key of its own for second factors -------------------------------------------------

def test_a_server_refuses_to_start_without_a_second_factor_key_of_its_own():
    assert load(PROD).returncode == 0
    for change in ({"ARGONAUTH_MFA_KEY": ""}, {"ARGONAUTH_MFA_KEY": "short"}, {"ARGONAUTH_MFA_KEY": PROD["ARGONAUTH_SECRET_KEY"]}):
        refused = load({**PROD, **change})
        assert refused.returncode != 0 and "ARGONAUTH_MFA_KEY" in refused.stderr, change
    # A dev machine may leave it out
    assert load({**PROD, "ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": "http://localhost:1630", "ARGONAUTH_MFA_KEY": ""}).returncode == 0


def test_second_factors_do_not_depend_on_the_secret_key(settings):
    frodo = make_user()
    totp.TOTP.activate(frodo, SECRET)
    stored = Authenticator.objects.get(user=frodo).data["secret"]
    assert not _readable_with(_fernet_from("argonauth.mfa.secret", settings.SECRET_KEY), stored)
    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "an entirely new secret key, nothing kept", []
    assert _signs_in_with_code(frodo, SECRET)


def _rows_in_every_form(settings):
    """One account with each form a row can be found in: in the clear, under the old
    SECRET_KEY-derived key, under an old second-factor key, and current."""
    legacy = _fernet_from("argonauth.mfa.secret", settings.SECRET_KEY)
    old_key = "the second-factor key before this one"
    people = {}
    for name, sealed in (
        ("clear", lambda text: text),
        ("legacy", lambda text: "enc1:" + legacy.encrypt(text.encode()).decode()),
        ("oldkey", lambda text: "enc2:" + _fernet_from("argonauth.mfa.key", old_key).encrypt(text.encode()).decode()),
        ("current", None),
    ):
        user = make_user(name)
        if sealed is None:
            totp.TOTP.activate(user, SECRET)
            RecoveryCodes.activate(user)
        else:
            Authenticator.objects.create(user=user, type=Authenticator.Type.TOTP, data={"secret": sealed(SECRET)})
            Authenticator.objects.create(user=user, type=Authenticator.Type.RECOVERY_CODES, data={"seed": sealed("ab" * 40), "used_mask": 0})
        people[name] = user
    settings.SECOND_FACTOR_KEY_FALLBACKS = [old_key]
    settings.SECOND_FACTOR_PLAINTEXT_ACCEPTED = True  # a dev database with rows from before encryption
    return people, old_key


def test_the_reencrypt_command_reads_every_form_and_can_be_run_again(settings):
    people, old_key = _rows_in_every_form(settings)
    out = StringIO()
    call_command("reencrypt_second_factors", stdout=out)
    assert "6 re-encrypted, 2 already current, 0 unreadable" in out.getvalue()
    current = _fernet_from("argonauth.mfa.key", settings.SECOND_FACTOR_KEY)
    for row in Authenticator.objects.all():
        stored = row.data.get("secret") or row.data["seed"]
        assert stored.startswith("enc2:") and _readable_with(current, stored), row.data
        assert SECRET not in json.dumps(row.data) and not _readable_with(_fernet_from("argonauth.mfa.key", old_key), stored)
    out = StringIO()
    call_command("reencrypt_second_factors", stdout=out)
    assert "0 re-encrypted, 8 already current, 0 unreadable" in out.getvalue()
    # With the old keys gone, everyone still signs in
    settings.SECOND_FACTOR_KEY_FALLBACKS, settings.SECRET_KEY_FALLBACKS = [], []
    settings.SECRET_KEY = "a different secret key, as after a leak"
    for user in people.values():
        assert _signs_in_with_code(user, SECRET), user.username


def test_the_reencrypt_command_fails_and_changes_nothing_when_a_row_cannot_be_read(settings):
    people, _ = _rows_in_every_form(settings)
    settings.SECOND_FACTOR_KEY_FALLBACKS = []  # the old second-factor key forgotten too soon
    before = {row.pk: row.data for row in Authenticator.objects.filter(user=people["oldkey"])}
    out, err = StringIO(), StringIO()
    with pytest.raises(CommandError, match="could not be read"):
        call_command("reencrypt_second_factors", stdout=out, stderr=err)
    assert "4 re-encrypted, 2 already current, 2 unreadable" in out.getvalue()
    assert {row.pk: row.data for row in Authenticator.objects.filter(user=people["oldkey"])} == before


def test_a_second_factor_stored_in_the_clear_is_encrypted_when_it_is_next_used(settings):
    settings.SECOND_FACTOR_PLAINTEXT_ACCEPTED = True  # a dev database that allows it (third pass)
    frodo = make_user()
    Authenticator.objects.create(user=frodo, type=Authenticator.Type.TOTP, data={"secret": SECRET})
    assert _signs_in_with_code(frodo, SECRET)
    assert Authenticator.objects.get(user=frodo).data["secret"].startswith("enc2:")


def test_after_the_runbook_for_a_leak_the_leaked_keys_open_nothing(settings):
    """docs/OPERATIONS.md, "After a leak": new secret key with no old one kept; new second-factor
    key with the old one kept only for the re-encryption; then the old one removed."""
    frodo = make_user()
    totp.TOTP.activate(frodo, SECRET)
    extra = EmailAddress.objects.create(user=frodo, email="mine@example.com", verified=False, primary=False)
    forged = EmailConfirmationHMAC(extra).key
    leaked_secret, leaked_mfa = settings.SECRET_KEY, settings.SECOND_FACTOR_KEY

    settings.SECRET_KEY, settings.SECRET_KEY_FALLBACKS = "a new secret key, chosen after the leak, fifty-odd chars", []
    settings.SECOND_FACTOR_KEY, settings.SECOND_FACTOR_KEY_FALLBACKS = "a new second-factor key, chosen after the leak", [leaked_mfa]
    call_command("reencrypt_second_factors", stdout=StringIO())
    settings.SECOND_FACTOR_KEY_FALLBACKS = []
    call_command("end_all_sessions", "--yes", stdout=StringIO())

    stored = Authenticator.objects.get(user=frodo).data["secret"]
    for label, key in (("argonauth.mfa.key", leaked_mfa), ("argonauth.mfa.secret", leaked_secret), ("argonauth.mfa.key", leaked_secret)):
        assert not _readable_with(_fernet_from(label, key), stored)
    assert EmailConfirmationHMAC.from_key(forged) is None
    assert _signs_in_with_code(frodo, SECRET)


def test_end_all_sessions_signs_everybody_out():
    from allauth.usersessions.models import UserSession

    frodo, sam = make_user(), make_user("sam", "Sam")
    browsers = []
    for user in (frodo, sam):
        browser = Client()
        browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD})
        assert browser.get("/").status_code == 200
        browsers.append(browser)
    out = StringIO()
    call_command("end_all_sessions", "--yes", stdout=out)
    assert "session(s) ended" in out.getvalue() and not UserSession.objects.exists()
    for browser in browsers:
        assert browser.get("/").status_code == 302


# --- S-07: error mail ----------------------------------------------------------------------------

def _boom(request, n=0):
    raise RuntimeError(f"failure number {n}")


def _bang(request):
    raise KeyError("another kind")


def _fine(request):
    return HttpResponse("fine")


urlpatterns = [path("boom/<int:n>/", _boom), path("bang/", _bang), path("fine/", _fine)]


@pytest.fixture
def admins(settings):
    settings.ADMINS = [("Admin", "admin@example.com")]
    settings.ERROR_MAIL_INTERVAL = 900
    mail.outbox.clear()
    return settings


def _error_mails():
    return [m for m in mail.outbox if m.to == ["admin@example.com"]]


def test_a_malformed_body_on_an_unknown_page_is_a_quiet_404(admins):
    browser = Client(enforce_csrf_checks=True, raise_request_exception=False)
    browser.cookies["csrftoken"] = "x" * 32
    response = browser.generic("POST", "/no-such-page/", b"not multipart at all" * 1000, content_type="multipart/form-data; boundary=x")
    assert response.status_code == 404 and not _error_mails()


def test_too_many_form_fields_is_a_400_and_no_mail(admins):
    body = "&".join(f"f{i}=1" for i in range(1001))
    for page in ("/accounts/login/", "/identity/o/api/token", "/no-such-page/"):
        response = Client(raise_request_exception=False).generic("POST", page, body, content_type="application/x-www-form-urlencoded")
        assert response.status_code in (400, 404), (page, response.status_code)
    assert not _error_mails()


def test_a_request_for_another_host_is_not_mailed(admins):
    assert Client().get("/accounts/login/", HTTP_HOST="evil.example").status_code == 400
    assert not _error_mails()


def test_one_mail_for_each_kind_of_failure_then_a_count_of_the_rest(admins):
    admins.ROOT_URLCONF = __name__
    admins.ERROR_MAIL_INTERVAL = 1
    browser = Client(raise_request_exception=False)
    for n in range(5):  # one kind, however the address varies
        assert browser.get(f"/boom/{n}/").status_code == 500
    assert browser.get("/bang/").status_code == 500  # another kind
    mails = _error_mails()
    assert len(mails) == 2, [m.subject for m in mails]
    assert "RuntimeError" in mails[0].body and "KeyError" in mails[1].body
    time.sleep(1.1)
    browser.get("/boom/99/")
    mails = _error_mails()
    assert len(mails) == 3 and "4 more failure(s) of this kind" in mails[2].body and "(+4 not mailed)" in mails[2].subject


def test_many_kinds_of_failure_together_are_capped(admins):
    admins.ERROR_MAIL_MAX_PER_INTERVAL = 3
    request_logger = logging.getLogger("django.request")
    for n in range(8):
        try:
            raise type(f"Failure{n}", (Exception,), {})()
        except Exception:
            request_logger.error("Internal Server Error: %s", "/x", exc_info=True, extra={"status_code": 500})
    assert len(_error_mails()) == 3


# --- S-08: the cache --------------------------------------------------------------------------

@pytest.fixture
def db_cache(settings):
    from django.core.cache import caches
    from django.db import connection

    settings.CACHES = {"default": {"BACKEND": "argonauth.cache.KeepingDatabaseCache", "LOCATION": "ops_cache"}}
    call_command("createcachetable", verbosity=0)
    yield caches["default"]
    with connection.cursor() as cursor:
        cursor.execute("DROP TABLE ops_cache")


def _rows(table="ops_cache"):
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        return cursor.fetchone()[0]


def test_a_cache_write_does_not_count_the_table(db_cache):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    db_cache.set("warm", 1, 300)
    with CaptureQueriesContext(connection) as queries:
        for n in range(20):
            db_cache.set(f"k{n}", n, 300)
            db_cache.add(f"a{n}", n, 300)
    assert not [q["sql"] for q in queries if "COUNT(" in q["sql"].upper()]
    assert db_cache.get("k3") == 3 and db_cache.get("a19") == 19


def test_expired_cache_rows_are_cleared_as_the_cache_is_written_and_live_ones_never(db_cache, settings):
    settings.CACHE_PURGE_EVERY, settings.CACHE_PURGE_BATCH = 5, 4
    for n in range(30):
        db_cache.set(f"gone{n}", n, -1)
    db_cache.set("kept", "yes", 300)
    for n in range(20):
        db_cache.set(f"live{n}", n, 300)
    # Each fifth write removed at most four expired rows: bounded work, and no live row touched
    assert 30 + 21 - 4 * (51 // 5) <= _rows() < 51
    assert db_cache.get("kept") == "yes" and all(db_cache.get(f"live{n}") == n for n in range(20))
    # Housekeeping takes the rest, batch by batch
    before = _rows()
    assert db_cache.delete_expired() == before - 21 and _rows() == 21


def test_the_cache_tables_expiry_column_is_indexed(db_cache):
    from django.db import connection

    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, "ops_cache")
    assert any(c["index"] and c["columns"] == ["expires"] for c in constraints.values())


# --- R-38: the account log is pruned -------------------------------------------------------------

def test_housekeeping_prunes_old_account_log_lines_but_keeps_admin_actions(settings):
    from accounts.models import AccountEvent

    settings.ACCOUNT_LOG_KEPT = timedelta(days=730)
    frodo = make_user()
    AccountEvent.objects.all().delete()
    for kind in ("signed_in", "wrong_password", "two_factor_removed_by_admin", "password_set_by_admin", "disabled", "username_changed"):
        AccountEvent.objects.create(user=frodo, kind=kind)
    AccountEvent.objects.update(at=timezone.now() - timedelta(days=731))
    AccountEvent.objects.create(user=frodo, kind="signed_in", detail="recent")
    out = StringIO()
    call_command("housekeeping", stdout=out)
    assert "2 old account-log line(s)" in out.getvalue()
    assert sorted(AccountEvent.objects.values_list("kind", flat=True)) == sorted(
        ["signed_in", "two_factor_removed_by_admin", "password_set_by_admin", "disabled", "username_changed"]
    )
    assert AccountEvent.objects.get(kind="signed_in").detail == "recent"


# --- S-15, R-33: erasure and restores -------------------------------------------------------------

def test_an_erasure_is_noted_outside_the_database_with_no_personal_data(settings, tmp_path, django_capture_on_commit_callbacks):
    from accounts.erasure import erase

    settings.ERASURE_LIST_FILE = tmp_path / "erasures.log"
    frodo = make_user()
    with django_capture_on_commit_callbacks(execute=True):  # the line is written when the erasure commits
        erase(frodo)
    line = settings.ERASURE_LIST_FILE.read_text()
    assert re.fullmatch(rf"\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\dZ {frodo.pk}\n", line), line
    assert "frodo" not in line.lower()


def test_the_privacy_page_says_how_long_backups_are_kept(client):
    page = client.get("/privacy/").content.decode()
    assert "Nightly backups" in page and "30 days" in page


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "argonauth"
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker" / "secrets").mkdir(parents=True)
    (root / "docker" / ".env").write_text((REPO / "docker" / ".env.prod.example").read_text())
    shims = tmp_path / "bin"
    shims.mkdir()
    # A stand-in docker: nothing is running, and the database takes whatever it is given
    (shims / "docker").write_text('#!/bin/sh\ncase "$1" in\n  ps) exit 0 ;;\n  inspect) exit 1 ;;\n  exec) cat >/dev/null; exit 0 ;;\nesac\nexit 1\n')
    (shims / "docker").chmod(0o755)
    return root, shims


def _restore(root, shims, dump, answer):
    env = {**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"}
    return subprocess.run(["sh", str(root / "deploy" / "restore.sh"), str(dump)], input=answer + "\n", capture_output=True, text=True, env=env)


@needs_sh
def test_a_restore_warns_asks_and_lists_the_erasures_to_make_again(checkout):
    root, shims = checkout
    dump = root / "backups" / "argonauth-2026-12-01T0330Z.sql.gz"
    dump.parent.mkdir()
    dump.write_bytes(gzip.compress(b"CREATE DATABASE `argonauth`;\nUSE `argonauth`;\nCREATE TABLE t (i int);\n"
                                   b"-- Dump completed on 2026-12-01  3:30:00\n"))
    (root / "docker" / "secrets" / "erasures.log").write_text(
        "2026-11-30T10:00:00Z 11111111-1111-1111-1111-111111111111\n"
        "2026-12-01T03:30:40Z 22222222-2222-2222-2222-222222222222\n"
        "2026-12-04T18:12:03Z 33333333-3333-3333-3333-333333333333\n"
    )
    refused = _restore(root, shims, dump, "yes")
    assert refused.returncode == 1 and "erased since then are back" in refused.stdout and "not confirmed" in refused.stdout
    done = _restore(root, shims, dump, "restore")
    assert done.returncode == 0, done.stderr
    assert "2 account(s) were erased after this dump" in done.stdout
    for account in ("22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"):
        assert f"docker compose run --rm argonauth python manage.py erase_account --id {account} --yes" in done.stdout
    assert "11111111" not in done.stdout


@needs_sh
@pytest.mark.parametrize("keep", ["00", "000", "0x1", " 1"])
def test_backup_refuses_a_keep_setting_that_is_zero_however_it_is_written(tmp_path, keep):
    root = tmp_path / "argonauth"
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker").mkdir()
    (root / "backups").mkdir()
    (root / "backups" / "argonauth-2026-01-01T0330Z.sql.gz").write_text("precious")
    (root / "docker" / ".env").write_text((REPO / "docker" / ".env.prod.example").read_text() + f"\nARGONAUTH_BACKUP_KEEP={keep}\n")
    done = subprocess.run(["sh", str(root / "deploy" / "backup.sh")], capture_output=True, text=True)
    assert done.returncode == 1 and "ARGONAUTH_BACKUP_KEEP" in done.stderr
    assert (root / "backups" / "argonauth-2026-01-01T0330Z.sql.gz").read_text() == "precious"


# --- E-13: CI ----------------------------------------------------------------------------------

def test_ci_actions_are_pinned_and_only_the_reporting_job_may_write():
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    uses = re.findall(r"uses: (\S+)", ci)
    assert uses and all(re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", u) for u in uses), uses
    top = ci.split("jobs:")[0]
    assert "contents: read" in top and "write" not in top
    assert ci.count("issues: write") == 1 and ci.index("issues: write") > ci.index("  report:")
