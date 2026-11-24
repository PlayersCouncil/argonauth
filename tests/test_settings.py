"""The settings module refuses unsafe combinations instead of running with them."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

APP = Path(__file__).resolve().parent.parent / "app"

PROD = {
    "SSO_SITE_URL": "https://auth.lotrtcgpc.net",
    "SSO_SECRET_KEY": "x" * 64,
    "SSO_DB_PASSWORD": "pw",
    "SSO_EMAIL_HOST": "smtp.example.com",
    "SSO_EMAIL_FROM": "Example Accounts <accounts@example.org>",
    "SSO_CONTACT_EMAIL": "accounts@example.org",
}


def load(env, code="import django; from django.conf import settings; django.setup(); print(settings.ALLOWED_HOSTS)"):
    """Import the settings in a fresh interpreter with exactly this environment."""
    full = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **env}
    return subprocess.run([sys.executable, "-c", code], cwd=APP, env=full, capture_output=True, text=True)


def test_production_shape_loads_with_exactly_one_allowed_host():
    result = load(PROD)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['auth.lotrtcgpc.net']"


@pytest.mark.parametrize(
    "change",
    [
        {"SSO_SITE_URL": "http://auth.lotrtcgpc.net"},  # not https
        {"SSO_SITE_URL": "https://auth.lotrtcgpc.net/path"},
        {"SSO_SITE_URL": ""},
        {"SSO_SECRET_KEY": "short"},
        {"SSO_SECRET_KEY": ""},
        {"SSO_DB_PASSWORD": ""},
        {"SSO_EMAIL_HOST": ""},
        {"SSO_EMAIL_FROM": ""},  # a server has no default sender...
        {"SSO_CONTACT_EMAIL": ""},  # ...and no default address to write to
        {"SSO_DB_ENGINE": "sqlite"},
        {"SSO_SERVE_STATIC": "1"},
        {"SSO_DEBUG": "1"},
        {"SSO_DUMMY_PROVIDER": "1"},
        {"SSO_RATE_LIMIT_SCALE": "30"},
        {"DISCORD_CLIENT_ID": "id-without-secret"},
    ],
)
def test_unsafe_production_settings_refuse_to_load(change):
    result = load({**PROD, **change})
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr


def test_security_settings():
    assert settings.ACCOUNT_EMAIL_VERIFICATION == "mandatory"
    assert settings.SOCIALACCOUNT_AUTO_SIGNUP is False
    assert settings.SOCIALACCOUNT_EMAIL_AUTHENTICATION is False
    assert settings.ACCOUNT_REAUTHENTICATION_REQUIRED is True
    assert settings.X_FRAME_OPTIONS == "DENY"
    assert settings.SESSION_COOKIE_HTTPONLY is True


def test_production_uses_argon2_and_secure_cookies():
    code = (
        "import django; from django.conf import settings as s; django.setup();"
        "print(s.PASSWORD_HASHERS[0], s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_HSTS_SECONDS > 0, s.DEBUG)"
    )
    full = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **PROD}
    result = subprocess.run([sys.executable, "-c", code], cwd=APP, env=full, capture_output=True, text=True)
    assert result.stdout.split() == [
        "argonauth.hashers.Argon2Hasher", "True", "True", "True", "False",
    ], result.stderr


def test_the_env_examples_name_no_real_site_and_every_setting_reaches_the_app():
    """Someone else's copy must not point at anybody's live servers, and a setting in an
    example that compose does not hand to the app would be silently ignored."""
    import re

    docker = APP.parent / "docker"
    compose = (docker / "docker-compose.yml").read_text()
    handled_outside_the_app = {"SSO_BACKUP_PASSPHRASE_FILE", "SSO_BACKUP_S3_URI", "SSO_BACKUP_KEEP"}  # deploy/backup.sh
    for name in (".env.local.example", ".env.prod.example"):
        text = (docker / name).read_text()
        hosts = set(re.findall(r"https?://([A-Za-z0-9.-]+)", text))
        assert all(h == "localhost" or h.endswith("example.org") for h in hosts), (name, hosts)
        assert "ARGONAUTH_" not in text
        for setting in set(re.findall(r"(?m)^#?(SSO_[A-Z0-9_]+)=", text)) - handled_outside_the_app:
            assert setting in compose, (name, setting)
