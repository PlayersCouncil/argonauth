"""Settings for the test suite: the real settings module, loaded with a test environment.

Defaults to SQLite so the suite runs anywhere. CI (and anyone who sets
ARGONAUTH_DB_ENGINE=mariadb with the ARGONAUTH_DB_* variables) runs the same
tests against MariaDB, which is what production uses.
"""
import os

os.environ.setdefault("ARGONAUTH_LOCAL", "1")
os.environ.setdefault("ARGONAUTH_SITE_URL", "http://testserver")
os.environ.setdefault("ARGONAUTH_SECRET_KEY", "test-only")
os.environ.setdefault("ARGONAUTH_DB_ENGINE", "sqlite")
os.environ.setdefault("ARGONAUTH_EMAIL_URL", "smtp://unused")

from argonauth.settings import *  # noqa: E402,F401,F403

EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
# Fast hashing; the real hasher list is asserted in test_settings.py
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# The suite looks at the pages people will see; the dev strip has tests of its own (test_dev_banner.py)
DEV_BANNER = False

# Tests post forms instantly; the timing rule has tests of its own (test_signup_timing.py)
SIGNUP_MIN_SECONDS = 0

# A throwaway signing key per test run
from oidc.keys import new_signing_key_pem  # noqa: E402

IDP_OIDC_PRIVATE_KEY = new_signing_key_pem()

# The stand-in social provider, as the local stack has it
INSTALLED_APPS.append("allauth.socialaccount.providers.dummy")  # noqa: F405
SOCIALACCOUNT_PROVIDERS["dummy"] = {}  # noqa: F405

# No collectstatic step in the unit tests, so no manifest of content-named files to look names up in
STORAGES = {**STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}  # noqa: F405
MAIL_RETRY_PAUSES = (0, 0, 0)  # tried again at once: the tests do not wait out real pauses
