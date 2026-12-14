"""The 2026-11-23 audit: settings, cookies, logs and the deploy scripts (R-06, R-08, R-13,
R-14, R-21, R-35, R-38). The scripts are also run against a real database by hand."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from django.core import signing

from .helpers import make_user
from .test_settings import PROD, load

pytestmark = pytest.mark.django_db
REPO = Path(__file__).resolve().parent.parent
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")
PRINT = "import django; from django.conf import settings as s; django.setup(); print({})"


# --- R-08 -----------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["https://auth.lotrtcgpc.net", "http://auth.lotrtcgpc.net", "http://203.0.113.5:1630"])
def test_local_mode_is_refused_for_an_address_that_is_not_this_machine(url):
    refused = load({**PROD, "ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": url})
    assert refused.returncode != 0 and "ARGONAUTH_LOCAL=1 is for a dev machine" in refused.stderr


@pytest.mark.parametrize("url", ["http://localhost:1630", "http://127.0.0.1:1630", "http://auth.localhost", "http://argonauth.test"])
def test_local_mode_is_allowed_on_this_machine(url):
    assert load({**PROD, "ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": url}).returncode == 0


def test_the_dev_seed_refuses_by_itself(settings):
    from django.core.management import CommandError, call_command

    settings.SITE_URL = "http://auth.lotrtcgpc.net"
    with pytest.raises(CommandError, match="local development"):
        call_command("seed_dev")


# --- R-14, R-35 --------------------------------------------------------------------------------

def test_over_https_the_session_and_csrf_cookies_can_only_be_set_by_this_host():
    out = load(PROD, PRINT.format("s.SESSION_COOKIE_NAME, s.CSRF_COOKIE_NAME, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SESSION_COOKIE_DOMAIN, s.CSRF_COOKIE_DOMAIN, s.SESSION_COOKIE_PATH"))
    assert out.stdout.split() == ["__Host-sessionid", "__Host-csrftoken", "True", "True", "None", "None", "/"], out.stderr
    local = load({**PROD, "ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": "http://localhost:1630"}, PRINT.format("s.SESSION_COOKIE_NAME, s.CSRF_COOKIE_NAME"))
    assert local.stdout.split() == ["sessionid", "csrftoken"]  # a browser refuses the prefix over plain http


def test_a_verification_link_made_for_another_site_with_the_same_key_is_refused(client):
    from allauth.account.models import EmailAddress, EmailConfirmationHMAC

    mallory = make_user("mallory")
    address = EmailAddress.objects.create(user=mallory, email="victim@example.org", verified=False, primary=False)
    for foreign in (signing.dumps(address.pk, salt="account"), signing.dumps(address.pk, salt="account:https://dev-auth.example.org")):
        client.post(f"/accounts/confirm-email/{foreign}/")
        address.refresh_from_db()
        assert not address.verified
    client.force_login(mallory)
    client.post(f"/accounts/confirm-email/{EmailConfirmationHMAC.create(address).key}/")
    address.refresh_from_db()
    assert address.verified


# --- R-21, R-38: logs -------------------------------------------------------------------------------

def test_the_apps_log_blanks_links_that_are_secrets_and_names_the_visitor():
    from argonauth import gunicorn_conf

    blank = gunicorn_conf.without_secrets
    assert blank("GET /accounts/password/reset/key/5a-d3adb33f/ HTTP/1.1") == "GET /accounts/password/reset/key/-/ HTTP/1.1"
    assert blank("POST /accounts/confirm-email/MQ:1abc:xyz_-/ HTTP/1.1") == "POST /accounts/confirm-email/-/ HTTP/1.1"
    assert blank("GET /accounts/confirm-email/ HTTP/1.1") == "GET /accounts/confirm-email/ HTTP/1.1"
    assert blank("GET /accounts/login/?next=/x HTTP/1.1") == "GET /accounts/login/?next=/x HTTP/1.1"
    assert gunicorn_conf.access_log_format.startswith("%({x-real-ip}i)s")
    assert "--config python:argonauth.gunicorn_conf" in (REPO / "docker" / "entrypoint.sh").read_text()


def test_nginx_keeps_those_links_out_of_its_log_and_limits_every_path():
    conf = (REPO / "deploy" / "nginx" / "site.conf.template").read_text()
    secret = re.search(r"location ~\*? \^/accounts/\(password/reset/key\|confirm-email\)/\. \{(.*?)\}", conf, re.S).group(1)
    assert "@INSTANCE@_secret_link" in secret and "$request_uri" not in conf.split("log_format")[1].split(";")[0]
    # Every proxied location has a request limit, counted per /64 for IPv6; and connections are limited
    locations = re.findall(r"location [^{]+\{([^}]*proxy_pass[^}]*)\}", conf)
    assert len(locations) == 8 and all("limit_req zone=" in body for body in locations)
    assert conf.count("limit_req_zone $@INSTANCE@_visitor") == 5 and "$binary_remote_addr zone" not in conf
    assert "limit_conn @INSTANCE@_connections" in conf and "client_body_timeout" in conf


def test_server_errors_are_mailed_to_whoever_is_named():
    out = load({**PROD, "ARGONAUTH_ERROR_EMAILS": "a@example.com, b@example.com"}, PRINT.format("[a for _, a in s.ADMINS]"))
    assert out.stdout.strip() == "['a@example.com', 'b@example.com']"
    assert load(PROD, PRINT.format("s.ADMINS")).stdout.strip() == "[]"


def test_wrong_passwords_and_recovery_codes_are_in_the_account_log(client):
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal import auth as totp

    from accounts.models import AccountEvent

    from .helpers import PASSWORD

    frodo = make_user()
    client.post("/accounts/login/", {"login": "frodo@example.com", "password": "wrong"})
    client.post("/accounts/login/", {"login": "nobody", "password": "wrong"})
    assert list(AccountEvent.objects.values_list("user__username", "kind")) == [("frodo", "wrong_password")]
    totp.TOTP.activate(frodo, totp.generate_totp_secret())
    code = RecoveryCodes.activate(frodo).get_unused_codes()[0]
    step = client.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert client.post(step["Location"], {"code": code}).status_code == 302
    assert AccountEvent.objects.filter(user=frodo, kind="recovery_code_used").count() == 1


# --- R-06: the backup script, as far as it can be run without a database -----------------------------

@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "argonauth"
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker").mkdir()
    return root


def backup(root, **settings):
    env = (REPO / "docker" / ".env.prod.example").read_text() + "".join(f"\n{k}={v}" for k, v in settings.items()) + "\n"
    (root / "docker" / ".env").write_text(env)
    return subprocess.run(["sh", str(root / "deploy" / "backup.sh")], capture_output=True, text=True)


@needs_sh
@pytest.mark.parametrize("keep", ["0", "-1", "many"])
def test_backup_refuses_a_keep_setting_that_would_delete_every_dump(checkout, keep):
    (checkout / "backups").mkdir()
    (checkout / "backups" / "argonauth-2026-01-01T0330Z.sql.gz").write_text("precious")
    done = backup(checkout, ARGONAUTH_BACKUP_KEEP=keep)
    assert done.returncode == 1 and "ARGONAUTH_BACKUP_KEEP" in done.stderr
    assert (checkout / "backups" / "argonauth-2026-01-01T0330Z.sql.gz").read_text() == "precious"


@needs_sh
def test_backup_will_not_send_an_unencrypted_dump_to_the_space(checkout):
    done = backup(checkout, ARGONAUTH_BACKUP_S3_URI="s3://example-backups/argonauth")
    assert done.returncode == 1 and "only encrypted" in done.stderr
    assert not list((checkout).glob("backups/*"))


def test_sessions_tokens_and_limit_state_are_left_out_of_dumps_and_emptied_by_a_restore():
    from django.apps import apps

    lib = (REPO / "deploy" / "lib.sh").read_text()
    left_out = re.search(r'^EMPTY_TABLES="([^"]+)"', lib, re.M).group(1).split()
    tables = {model._meta.db_table for model in apps.get_models()}
    assert set(left_out) - {"argonauth_cache"} <= tables  # every name is a real table
    assert {"django_session", "usersessions_usersession", "allauth_idp_oidc_token", "accounts_recognisedbrowser"} <= set(left_out)
    assert "--ignore-table-data" in (REPO / "deploy" / "backup.sh").read_text()
    assert "DELETE FROM" in (REPO / "deploy" / "restore.sh").read_text()
