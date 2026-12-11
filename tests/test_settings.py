"""The settings module refuses unsafe combinations instead of running with them."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

APP = Path(__file__).resolve().parent.parent / "app"

PROD = {
    "ARGONAUTH_SITE_URL": "https://auth.example.org",
    "ARGONAUTH_SECRET_KEY": "x" * 64,
    "ARGONAUTH_MFA_KEY": "m" * 64,
    "ARGONAUTH_DB_PASSWORD": "pw",
    "ARGONAUTH_EMAIL_URL": "smtp://mailer:secret@smtp.example.com",
    "ARGONAUTH_EMAIL_FROM": "Accounts <accounts@example.org>",
    "ARGONAUTH_CONTACT_EMAIL": "accounts@example.org",
}


def load(env, code="import django; from django.conf import settings; django.setup(); print(settings.ALLOWED_HOSTS)"):
    """Import the settings in a fresh interpreter with exactly this environment."""
    full = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **env}
    return subprocess.run([sys.executable, "-c", code], cwd=APP, env=full, capture_output=True, text=True)


def test_production_shape_loads_with_exactly_one_allowed_host():
    result = load(PROD)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['auth.example.org']"


@pytest.mark.parametrize(
    "change",
    [
        {"ARGONAUTH_SITE_URL": "http://auth.example.org"},  # not https
        {"ARGONAUTH_SITE_URL": "https://auth.example.org/path"},
        {"ARGONAUTH_SITE_URL": ""},
        {"ARGONAUTH_SECRET_KEY": "short"},
        {"ARGONAUTH_SECRET_KEY": ""},
        {"ARGONAUTH_DB_PASSWORD": ""},
        {"ARGONAUTH_EMAIL_URL": ""},
        {"ARGONAUTH_DB_ENGINE": "sqlite"},
        {"ARGONAUTH_SERVE_STATIC": "1"},
        {"ARGONAUTH_DEBUG": "1"},
        {"ARGONAUTH_DUMMY_PROVIDER": "1"},
        {"ARGONAUTH_RATE_LIMIT_SCALE": "30"},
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
