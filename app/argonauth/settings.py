"""Argonauth settings.

One module for every environment; everything that differs comes from the
environment (see docker/.env.*.example). There is no separate production
module to drift out of step.

ARGONAUTH_LOCAL=1 marks a development machine: plain http, throwaway secrets
and the local-only conveniences below are allowed. Without it, a missing or
unsafe value stops the app from starting instead of falling back to
something convenient.
"""
import os
import re
import tempfile
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    value = os.environ.get(name, "")
    return value if value != "" else default


def env_bool(name, default=False):
    value = env(name)
    if value is None:
        return default
    return value.lower() in ("1", "true", "yes", "on")


def env_required(name):
    value = env(name)
    if value is None:
        raise ImproperlyConfigured(f"{name} must be set")
    return value


def env_required_on_a_server(name, local_default, example):
    """A value with no safe default: a dev machine (ARGONAUTH_LOCAL, read when this is called)
    gets a harmless local one, and a server must say (no default names a real site)."""
    value = (env(name) or "").strip()
    if value:
        return value
    if LOCAL:
        return local_default
    raise ImproperlyConfigured(f"{name} must be set on a server, for example {example} (docker/.env.prod.example)")


LOCAL = env_bool("ARGONAUTH_LOCAL")

# A copy that is not the real site says so in a bright strip across the top of every page,
# so that it is never taken for the real one (accounts/templatetags: dev_banner). A dev
# machine's copy always does. A test copy on a server (dev-auth beside auth) is asked to
# with ARGONAUTH_DEV_BANNER=1: it is the one dev switch a server may set, since to the
# eye such a copy is the real site.
DEV_BANNER = LOCAL or env_bool("ARGONAUTH_DEV_BANNER")

# Django's own debug mode: tracebacks and technical 404 pages in the browser.
# Off even locally, so that what is seen locally is what users will see.
DEBUG = env_bool("ARGONAUTH_DEBUG")
if DEBUG and not LOCAL:
    raise ImproperlyConfigured("ARGONAUTH_DEBUG is for local development only (it needs ARGONAUTH_LOCAL=1)")

# The one address this site answers at, e.g. https://auth.example.org.
# It is also the token issuer, so it is a constant, never read from a request.
SITE_URL = env_required("ARGONAUTH_SITE_URL").rstrip("/")
_site = urlsplit(SITE_URL)
if _site.scheme not in ("http", "https") or not _site.hostname or _site.path:
    raise ImproperlyConfigured("ARGONAUTH_SITE_URL must look like https://host[:port]")
HTTPS = _site.scheme == "https"
if not LOCAL and not HTTPS:
    raise ImproperlyConfigured("ARGONAUTH_SITE_URL must be https unless ARGONAUTH_LOCAL=1")
# Local mode stops trusting the proxy's word for a visitor's address, speaks to a mail
# catcher without TLS, and allows the stand-in login provider and the seeded admin with its published
# password. It is for a machine only its owner can reach, so it is refused for any
# address that is not this machine's own (audit R-08).
_LOCAL_NAMES = ("localhost", "127.0.0.1", "::1", "testserver")
if LOCAL and not (_site.hostname in _LOCAL_NAMES or _site.hostname.endswith((".localhost", ".test"))):
    raise ImproperlyConfigured(
        f"ARGONAUTH_LOCAL=1 is for a dev machine: ARGONAUTH_SITE_URL must be localhost, not {_site.hostname}. "
        "On a server, leave ARGONAUTH_LOCAL empty (docker/.env.prod.example)."
    )
ALLOWED_HOSTS = [_site.hostname]
if LOCAL:
    # On a dev machine an app in another container cannot reach "localhost:1630"; it calls
    # the token, userinfo and Link API endpoints at the Docker host instead (Gemp's
    # argonauth.backchannel.url). Those other names for this site, comma-separated.
    # The issuer, and every address in the discovery document, stays ARGONAUTH_SITE_URL.
    # Not offered outside a dev machine: there apps use the public https address, through nginx.
    ALLOWED_HOSTS += [h.strip() for h in env("ARGONAUTH_EXTRA_HOSTS", "host.docker.internal").split(",") if h.strip()]
elif env("ARGONAUTH_EXTRA_HOSTS", ""):
    raise ImproperlyConfigured("ARGONAUTH_EXTRA_HOSTS is for local development only")
CSRF_TRUSTED_ORIGINS = [SITE_URL]

SECRET_KEY = env_required("ARGONAUTH_SECRET_KEY")
if not LOCAL and len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("ARGONAUTH_SECRET_KEY must be at least 50 characters")

# Keys this instance used before, comma-separated, newest first. What was signed or
# encrypted with one of them (sessions, links in emails, two-factor secrets) still reads.
SECRET_KEY_FALLBACKS = [k.strip() for k in env("ARGONAUTH_SECRET_KEY_OLD", "").split(",") if k.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "accounts",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.discord",
    "allauth.socialaccount.providers.google",
    "allauth.mfa",
    "allauth.usersessions",
    # The part that makes this a sign-in provider for other apps
    "allauth.idp.oidc",
    "oidc",
    "links",
    "modqueue",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "argonauth.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    # Before anything reads a form: one in an unreadable character set is a 400 (audit Q-20)
    "argonauth.errorpages.UnreadableCharsetMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware.AccountLanguageMiddleware",
    "accounts.middleware.StalePendingSignInMiddleware",
    "accounts.middleware.AnonymousSessionMiddleware",
    "accounts.middleware.RecognisedBrowserMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "accounts.middleware.SignedOutElsewhereMiddleware",
    "argonauth.middleware.StaffTwoFactorMiddleware",
    "accounts.two_factor.UnreadableSecondFactorMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    # Keeps the "Where you're signed in" list current
    "allauth.usersessions.middleware.UserSessionsMiddleware",
]

ROOT_URLCONF = "argonauth.urls"
WSGI_APPLICATION = "argonauth.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Our templates win over allauth's: this is the whole re-skinning mechanism
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context.argonauth",
                "modqueue.context.mod_queue",
            ],
        },
    },
]

# --- Database ----------------------------------------------------------------
# MariaDB everywhere it runs for real. SQLite exists only so the unit tests can
# run on a machine with no database server; it is refused outside local mode.
if env("ARGONAUTH_DB_ENGINE", "mariadb") == "sqlite":
    if not LOCAL:
        raise ImproperlyConfigured("SQLite is for tests only")
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": env("ARGONAUTH_DB_NAME", ":memory:")}}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.mysql",
            "HOST": env("ARGONAUTH_DB_HOST", "argonauth_db"),
            "PORT": env("ARGONAUTH_DB_PORT", "3306"),
            "NAME": env("ARGONAUTH_DB_NAME", "argonauth"),
            "USER": env("ARGONAUTH_DB_USER", "argonauth"),
            "PASSWORD": env_required("ARGONAUTH_DB_PASSWORD"),
            "CONN_MAX_AGE": 60,
            "OPTIONS": {"charset": "utf8mb4"},
        }
    }
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# models.W036: "MariaDB does not support unique constraints with conditions",
# about allauth's two email rules. They are enforced another way there:
# accounts/migrations/0003_email_rules_on_mariadb.py, tested in tests/test_email_rules.py.
SILENCED_SYSTEM_CHECKS = ["models.W036"]

# Rate limits and other short-lived state live in a table: no Redis to patch.
# Django's own backend evicts live rows once the table is "full"; this one deletes only
# expired ones (argonauth/cache.py, audit R-02). MAX_ENTRIES is therefore not a size
# limit: above it, every write first clears out expired rows.
CACHES = {
    "default": {
        "BACKEND": "argonauth.cache.KeepingDatabaseCache",
        "LOCATION": "argonauth_cache",
        "OPTIONS": {"MAX_ENTRIES": 100_000},
    }
}

# --- Accounts ----------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"
# One backend (accounts/backends.py): Django's ModelBackend (permissions included) with allauth's
# sign-in rules. With Django's own backend listed as well, every wrong password was hashed
# twice and usernames were matched a second way (audit R-01, R-03).
AUTHENTICATION_BACKENDS = ["accounts.backends.SignInBackend"]
PASSWORD_HASHERS = [
    "argonauth.hashers.Argon2Hasher",  # Argon2id sized for the container: see that file
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ("username", "email", "display_name")},
    },
]

ACCOUNT_LOGIN_METHODS = {"username", "email"}
ACCOUNT_SIGNUP_FIELDS = ["username*", "email*", "password1*", "password2*"]
ACCOUNT_SIGNUP_FORM_CLASS = "accounts.forms.SignupExtras"
ACCOUNT_FORMS = {
    "login": "accounts.allauth_forms.LoginForm",
    "signup": "accounts.allauth_forms.SignupForm",
    "change_password": "accounts.allauth_forms.ChangePasswordForm",
    "reset_password": "accounts.allauth_forms.ResetPasswordForm",
}
# Rate limits, stated here so that an allauth upgrade cannot change them
# quietly. "ip" limits are scaled by ARGONAUTH_RATE_LIMIT_SCALE, which exists
# for one reason: the browser tests sign up and sign in hundreds of times a
# minute from a single address. Local only; per-account limits never scale.
RATE_LIMIT_SCALE = int(env("ARGONAUTH_RATE_LIMIT_SCALE", "1"))
if RATE_LIMIT_SCALE != 1 and not LOCAL:
    raise ImproperlyConfigured("ARGONAUTH_RATE_LIMIT_SCALE is for local development only")


# How long the second step of a sign-in stays shut after five wrong codes.
# Shortened only on a dev machine, so the browser tests can watch it lapse.
LOCKOUT_SECONDS = int(env("ARGONAUTH_LOCKOUT_SECONDS", "300"))
if LOCKOUT_SECONDS != 300 and not LOCAL:
    raise ImproperlyConfigured("ARGONAUTH_LOCKOUT_SECONDS is for local development only")
# How long before a verification email to the same address is sent again.
RESEND_SECONDS = int(env("ARGONAUTH_RESEND_SECONDS", "60"))
if RESEND_SECONDS != 60 and not LOCAL:
    raise ImproperlyConfigured("ARGONAUTH_RESEND_SECONDS is for local development only")


def _ip(count, period):
    return f"{count * RATE_LIMIT_SCALE}/{period}/ip"


ACCOUNT_RATE_LIMITS = {
    "signup": _ip(10, "m"),
    "login": _ip(30, "m"),
    # Wrong second-factor codes: five per account every five minutes. (Wrong passwords
    # are not counted by allauth at all: accounts/throttle.py.)
    "login_failed": f"5/{LOCKOUT_SECONDS}s/key",
    "reset_password": f"{_ip(10, 'm')},3/m/key",
    "reset_password_from_key": _ip(20, "m"),
    # Above what anyone following the wrong-password wait can reach in a minute (three free,
    # then 1, 2, 4 ... seconds: eight checks), so that the wait's own countdown is never
    # overtaken by a whole-page "too many tries" (U4-03). The wait bounds wrong passwords.
    "reauthenticate": "10/m/user",
    "change_password": "10/m/user",
    "manage_email": "10/m/user",
    # One verification email per address a minute: the "Send Again" button counts the same time down
    "confirm_email": f"1/{RESEND_SECONDS}s/key",
}

# --- Wrong passwords (accounts/throttle.py, accounts/recognised.py) -------------------
# Every count here is taken before the password is hashed, so that requests sent together
# cannot slip past it.
# The first few wrong passwords for a name from one network address cost nothing; each one
# after that must wait before the next try: 1 second, 2, 4 ... up to PASSWORD_WAIT_MAX. The
# count is forgotten PASSWORD_WRONG_MEMORY seconds after the first wrong one, or at once
# when the right password is given.
PASSWORD_FREE_TRIES = 3
PASSWORD_WAIT_MAX = 60
PASSWORD_WRONG_MEMORY = 60 * 60
# The backstop against guessing at one name from many addresses (limit, seconds): past
# this, the name waits PASSWORD_WAIT_MAX between tries from anywhere, except from a browser
# recognised for the account. Far above what one person mistyping could reach.
PASSWORD_WRONG_ANYWHERE = (100, 60 * 60)
# Wrong passwords from one address, whoever they were aimed at (limit, seconds): against
# trying a few passwords on each of many names. Everyone behind that address shares it,
# so it says so when it refuses.
LOGIN_FAILURES_PER_ADDRESS = (10 * RATE_LIMIT_SCALE, 60)
# Password checks of any outcome from one address (limit, seconds), so that one address
# cannot keep the server busy hashing (right passwords at Change Password, over accounts of
# its own). It is the one limit that can refuse a right password, so it is the number of people
# behind one address who may sign in within the same minute.
PASSWORD_CHECKS_PER_ADDRESS = (10 * RATE_LIMIT_SCALE, 60)
# Password checks by signed-in sessions from one address ("Confirm It's You", Change
# Password), which the two counts above do not refuse (limit, seconds)
SIGNED_IN_PASSWORD_CHECKS_PER_ADDRESS = (30 * RATE_LIMIT_SCALE, 60)
# A browser that has completed a sign-in is recognised for that account (accounts/recognised.py):
# its own wait in place of the name's. How long its cookie lasts (renewed at each sign-in;
# RECOGNISED_COOKIE_NAME is with the other cookie names), how many one account keeps, and
# how long an unused one is kept.
RECOGNISED_COOKIE_AGE = 365 * 24 * 60 * 60
RECOGNISED_PER_ACCOUNT = 10
RECOGNISED_KEPT_UNUSED = 365 * 24 * 60 * 60
# --- end of wrong passwords ----------------------------------------------------------

# Which proofs "enter your password again" accepts, pinned so that an allauth upgrade
# cannot add one. The emailed code is only for accounts with no password: accounts/adapter.py.
ACCOUNT_REAUTHENTICATION_METHODS = ["password", "code", "mfa"]

# Verification, reset and "no such account" mails one network address may cause in a
# day, to any recipients (accounts/adapter.py). A household or an office is one address.
MAIL_CAUSED_PER_ADDRESS = (100 * RATE_LIMIT_SCALE, 24 * 60 * 60)
# "Nobody here has that address" and "that address already has an account": how many of
# the two together one recipient is sent in a day. (Scaled like the per-address limits:
# the browser tests register against the same seeded address run after run.)
UNWANTED_MAIL_PER_RECIPIENT = (2 * RATE_LIMIT_SCALE, 24 * 60 * 60)

# A sign-up form sent back sooner than this after it was drawn is a bot's.
# It gets the normal "check your email" page and nothing else happens.
SIGNUP_MIN_SECONDS = 2
SIGNUP_MAX_SECONDS = 6 * 60 * 60
# Always the 30-day sliding session below; no "remember me" box to think about
ACCOUNT_SESSION_REMEMBER = True
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_USERNAME_MIN_LENGTH = 3
ACCOUNT_USERNAME_VALIDATORS = "accounts.validators.username_validators"
ACCOUNT_ADAPTER = "accounts.adapter.AccountAdapter"
# Reserved names: words nobody may register. Whole names are rows in
# ReservedName, loaded by `manage.py import_reserved_names`; prefixes are
# checked here. Names from Gemp and the other older systems are not reserved
# (Ketura, 2026-11-22).
RESERVED_USERNAME_PREFIXES = ("archive_",)
RESERVED_USERNAMES = ("admin", "administrator", "moderator", "librarian", "playerscouncil", "decipher", "argonauth", "root", "support")
# Nobody changes their own username: they ask, and an admin approves it in the
# mod queue (accounts/username_requests.py). The name they had is then kept
# from everyone else for this long.
PREVIOUS_USERNAME_HELD_FOR = timedelta(days=30)
ACCOUNT_PRESERVE_USERNAME_CASING = True
# Email verification links are signed with the secret key and say only "address number N".
# The salt ties them to this site, so that another instance which was (wrongly) given the
# same secret key cannot mint links that verify addresses here (audit R-35).
ACCOUNT_SALT = f"account:{SITE_URL}"
# Pressing Confirm in the browser that just registered signs that person in (and carries
# on to the app that sent them, if one did). In any other browser it only verifies: the
# link alone never signs anybody in.
ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION = True
ACCOUNT_EMAIL_NOTIFICATIONS = True
ACCOUNT_REAUTHENTICATION_REQUIRED = True
# People never see the word "Argonauth": it is the repository's name. To them this is
# their PC account (Ketura, 2026-11-23).
ACCOUNT_EMAIL_SUBJECT_PREFIX = "[PC Account] "
# A field people never see; a filled one gets the normal "check your email" page
ACCOUNT_SIGNUP_FORM_HONEYPOT_FIELD = "website"
# After signing out people land on the sign-in page, not on a redirect to it
ACCOUNT_LOGOUT_ON_GET = False
LOGIN_REDIRECT_URL = "/"
ACCOUNT_LOGOUT_REDIRECT_URL = "/accounts/login/"

# Two-step sign-in: an authenticator app plus recovery codes. No passkeys yet.
MFA_ADAPTER = "accounts.mfa_adapter.MFAAdapter"  # secrets encrypted in the database
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TOTP_ISSUER = "Player's Council"  # the label in the person's authenticator app
MFA_RECOVERY_CODE_COUNT = 10
# One authenticator key per session while it is being set up, not a new one on every page
# load; and a second factor that cannot be read is told to the person, not a server error
MFA_FORMS = {
    "activate_totp": "accounts.totp_forms.ActivateTOTPForm",
    "authenticate": "accounts.totp_forms.AuthenticateForm",
    "reauthenticate": "accounts.totp_forms.ReauthenticateForm",
}
USERSESSIONS_TRACK_ACTIVITY = True

# Social logins are methods attached to an account, never the account.
SOCIALACCOUNT_ADAPTER = "accounts.connect_existing.SocialAccountAdapter"
SOCIALACCOUNT_FORMS = {"signup": "accounts.allauth_forms.SocialSignupForm"}
SOCIALACCOUNT_AUTO_SIGNUP = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False
# A provider appears on the sign-in page only once its client id is set.
SOCIALACCOUNT_PROVIDERS = {}
for _provider, _extra in {"discord": {}, "google": {"SCOPE": ["profile", "email"]}}.items():
    _id = env(f"{_provider.upper()}_CLIENT_ID")
    if _id:
        SOCIALACCOUNT_PROVIDERS[_provider] = {
            "APPS": [{"client_id": _id, "secret": env_required(f"{_provider.upper()}_CLIENT_SECRET")}],
            # PKCE toward the provider as well: a code stolen on its way back is no use alone
            "OAUTH_PKCE_ENABLED": True,
            **_extra,
        }

# --- Sign-In Provider (OIDC) -------------------------------------------------
# What is switched off is switched off in oidc/urls.py (no route exists) and
# asserted by tests/test_switched_off.py. These settings are the second lock.
IDP_OIDC_ADAPTER = "oidc.adapter.ArgonauthOIDCAdapter"
# Sign-out started by an app (Ketura, 2026-11-23). If the app sends the ID token it was
# given for the person now signed in (id_token_hint), the session is ended without
# asking: the person already pressed "Log Out" there, and only the app they signed in to
# holds that token. Without it the person is asked first, as before, since any site can
# link to the sign-out address.
IDP_OIDC_RP_INITIATED_LOGOUT_ASKS_FOR_OP_LOGOUT = False
IDP_OIDC_DCR_ENABLED = False
IDP_OIDC_CIMD_ENABLED = False
IDP_OIDC_INTROSPECTION_ENABLED = False
# Stated here rather than left at allauth's defaults, so that an upgrade cannot change them
# quietly (audit A-11). Every app is confidential: "none" (a public client redeeming codes
# with no secret) is not offered. docs/INTEGRATING.md promises that a code works for 60
# seconds; an ID token lasts 5 minutes.
IDP_OIDC_AUTH_METHODS = ["client_secret_basic", "client_secret_post"]
IDP_OIDC_AUTHORIZATION_CODE_EXPIRES_IN = 60
IDP_OIDC_ID_TOKEN_EXPIRES_IN = 300
# Apps read userinfo (and may call the Link API) straight after login, then
# keep their own session and never call back. Ten minutes covers that.
IDP_OIDC_ACCESS_TOKEN_EXPIRES_IN = 600
IDP_OIDC_ACCESS_TOKEN_FORMAT = "opaque"
# The key that signs ID tokens. A file in the mounted secrets folder, made at an
# installation's first start (`manage.py prepare`) and copied off the machine by hand.
# Empty here means no key yet: nothing serves until `prepare` has made one.
SIGNING_KEY_FILE = Path(env("ARGONAUTH_SIGNING_KEY_FILE", "/srv/secrets/oidc_signing_key.pem"))
IDP_OIDC_PRIVATE_KEY = SIGNING_KEY_FILE.read_text() if SIGNING_KEY_FILE.is_file() else ""

# --- Linked Accounts screen ---------------------------------------------------
# Where "Connect it" sends a person for each system: that app's own link page,
# since only the app can check its own passwords. Blank until the app has one.
LINK_CONNECT_URLS = {
    system: env(f"ARGONAUTH_LINK_URL_{system.upper()}", "") for system in ("gemp", "wiki", "forum")
}
# Shown even with nothing linked and nowhere to connect yet
LINK_ROWS_ALWAYS_SHOWN = ["gemp"]
# Where the PC Accounts screen sends people to claim their Red Book history. Blank: that
# sentence is not shown.
REDBOOK_URL = env("ARGONAUTH_REDBOOK_URL", "")

# Where processes of this installation leave the locks they share. The site and its
# scheduled jobs are two containers, and only one of them may be sending notices to the
# other sites at a time (accounts/notices.py), so in Docker this is a volume both mount
# (docker-compose.yml). Elsewhere the system's temporary folder serves.
RUN_DIR = Path(env("ARGONAUTH_RUN_DIR", "") or tempfile.gettempdir())

# --- Telling the other sites when an account changes (accounts/notices.py) ----
# A site is told once it has both an address to call and a secret to call it with. These
# are also the sites an app's client can belong to (`manage.py client save --site`): a
# site is told only about accounts that have signed in to one of its clients.
NOTIFY_SITES = ("gemp", "redbook", "wiki", "forum")
NOTIFY_RECEIVERS = {}
for _site in NOTIFY_SITES:
    _url = env(f"ARGONAUTH_NOTIFY_URL_{_site.upper()}", "").strip().rstrip("/")
    _secret = env(f"ARGONAUTH_NOTIFY_SECRET_{_site.upper()}", "").strip()
    if not _url:
        # Not called. A secret alone is what deploy/new-env.sh leaves ready for the day the
        # site has an address to be called at.
        continue
    if not _secret:
        raise ImproperlyConfigured(
            f"ARGONAUTH_NOTIFY_URL_{_site.upper()} is set, so ARGONAUTH_NOTIFY_SECRET_{_site.upper()} must be too."
        )
    _parts = urlsplit(_url)
    if _parts.scheme not in ("https", "http") or not _parts.hostname:
        raise ImproperlyConfigured(f"ARGONAUTH_NOTIFY_URL_{_site.upper()} must be a full http(s) address.")
    if "@" in _parts.netloc or _parts.query or _parts.fragment or "?" in _url or "#" in _url:
        # A name and password in the address would be sent in place of the secret, and a
        # query or fragment would end up in the middle of every call's path
        raise ImproperlyConfigured(
            f"ARGONAUTH_NOTIFY_URL_{_site.upper()} must be a plain address: no name or password before the host, "
            "no ?query and no #fragment."
        )
    try:
        _parts.port
    except ValueError:
        raise ImproperlyConfigured(f"ARGONAUTH_NOTIFY_URL_{_site.upper()} has a port that is not a number.") from None
    if not LOCAL and (_parts.scheme != "https" or len(_secret) < 32):
        # The secret is all that tells the other site the call is ours
        raise ImproperlyConfigured(
            f"ARGONAUTH_NOTIFY_URL_{_site.upper()} must be https, and its secret at least 32 characters "
            "(openssl rand -hex 32)."
        )
    NOTIFY_RECEIVERS[_site] = {"url": _url, "secret": _secret}

# --- The apps that sign people in here, as docker/.env declares them (oidc/declared.py) ---
# GEMP and RedBook are each declared by a redirect address and a secret, and registered
# (or brought up to date) at every start, so that docker/.env is the one place an
# installation's apps are written down. What an app may assert and see is the same in
# every installation, so it is fixed here and not asked for. An app left undeclared is not
# touched: one registered by `manage.py client save` stays as that command left it.
_CLIENT_PRESETS = {
    "gemp": {"name": "GEMP", "system": "gemp", "visible": {"gemp": "all"}},
    "redbook": {"name": "RedBook", "system": "", "visible": {"tlhh": "all", "cc": "all", "gemp": "primary"}},
}
DECLARED_CLIENTS = []
for _site, _preset in _CLIENT_PRESETS.items():
    _prefix = f"ARGONAUTH_CLIENT_{_site.upper()}"
    _redirects = env(f"{_prefix}_REDIRECT_URI", "").replace(",", " ").split()
    _secret = env(f"{_prefix}_SECRET", "").strip()
    if not _redirects:
        # Not declared. A secret alone is what deploy/new-env.sh leaves ready for later.
        continue
    if not _secret:
        raise ImproperlyConfigured(f"{_prefix}_REDIRECT_URI is set, so {_prefix}_SECRET must be too.")
    if not LOCAL and len(_secret) < 32:
        raise ImproperlyConfigured(f"{_prefix}_SECRET must be at least 32 characters (openssl rand -hex 32).")
    if _secret == NOTIFY_RECEIVERS.get(_site, {}).get("secret"):
        raise ImproperlyConfigured(f"{_prefix}_SECRET and ARGONAUTH_NOTIFY_SECRET_{_site.upper()} must be two different values.")
    DECLARED_CLIENTS.append({
        "client_id": env(f"{_prefix}_ID", _site).strip(),
        "secret": _secret,
        "redirect_uris": _redirects,
        # Left out: whatever is registered already is kept
        "post_logout_uris": env(f"{_prefix}_POST_LOGOUT_URI", "").replace(",", " ").split() or None,
        "site": _site,
        **_preset,
    })
if len({_client["client_id"] for _client in DECLARED_CLIENTS}) != len(DECLARED_CLIENTS):
    raise ImproperlyConfigured("Two apps in docker/.env have the same ID (ARGONAUTH_CLIENT_<SITE>_ID): each needs its own.")

# --- The first admin (accounts/first_admin.py) ----------------------------------
# While the installation has no admin, the account named here is made at start, and the
# container's log gives the link at which its password is chosen. With an admin in place
# these two do nothing.
FIRST_ADMIN = None
_admin_username = env("ARGONAUTH_ADMIN_USERNAME", "").strip()
_admin_email = env("ARGONAUTH_ADMIN_EMAIL", "").strip().lower()
if _admin_username or _admin_email:
    if not (_admin_username and _admin_email):
        raise ImproperlyConfigured("ARGONAUTH_ADMIN_USERNAME and ARGONAUTH_ADMIN_EMAIL go together: set both, or neither.")
    FIRST_ADMIN = {"username": _admin_username, "email": _admin_email}

# --- Limits on the apps' own servers (token endpoint and Link API) -------------
# Each is (limit, period in seconds); the numbers come from docker/.env, a minute each.
# nginx has limits of its own in front of these (ARGONAUTH_NGINX_*, deploy/nginx-conf.sh).
def _per_minute(name, default, scaled=False):
    count = int(env(name, str(default)))
    if count < 1:
        raise ImproperlyConfigured(f"{name} must be a whole number above 0")
    return (count * (RATE_LIMIT_SCALE if scaled else 1), 60)


# Client secrets checked (the slow hash) for one app: from one address; and wrong ones from
# all addresses together, held only against addresses that have sent one. A secret found
# right is remembered while in use and never counted, so these limit wrong secrets
# (oidc/clients.py, check_secret).
CLIENT_SECRET_CHECKS = {
    "per_address": _per_minute("ARGONAUTH_SECRET_CHECKS_PER_ADDRESS", 30, scaled=True),
    "per_client": _per_minute("ARGONAUTH_SECRET_CHECKS_PER_CLIENT", 120),
}
# How many of the process's threads may be hashing app secrets at once, and how long (in
# seconds) a check waits for one of them before the app is told to try again in a second.
# A remembered right secret needs no slot (oidc/clients.py, check_secret). With gunicorn's
# four threads, two slots leave two threads for every other page whatever strangers send.
# The wait is short because a thread waiting for a slot is a thread no page can use.
CLIENT_SECRET_HASHING_SLOTS = int(env("ARGONAUTH_SECRET_HASHING_SLOTS", "2"))
if CLIENT_SECRET_HASHING_SLOTS < 1:
    raise ImproperlyConfigured("ARGONAUTH_SECRET_HASHING_SLOTS must be a whole number above 0")
CLIENT_SECRET_SLOT_WAIT = 0.5
LINK_API_RATE_LIMITS = {
    # Calls from one address that fail to authenticate, whatever is wrong with them
    "auth_per_ip": _per_minute("ARGONAUTH_LINK_API_FAILURES_PER_ADDRESS", 60, scaled=True),
    # All calls by one app. GEMP looks a link up every time someone enters a GEMP account,
    # and checks a few hundred at once when it checks profiles.
    "per_client": _per_minute("ARGONAUTH_LINK_API_CALLS_PER_CLIENT", 1000),
    "per_user": (20, 3600),       # link assertions for one person by one app
}

# A stand-in provider with a form instead of a real service, so the social
# flows (sign-up, connect, "you already have an account") can be walked through
# and browser-tested without Discord or Google credentials. Local only.
if env_bool("ARGONAUTH_DUMMY_PROVIDER"):
    if not LOCAL:
        raise ImproperlyConfigured("ARGONAUTH_DUMMY_PROVIDER is for local development only")
    INSTALLED_APPS.append("allauth.socialaccount.providers.dummy")
    SOCIALACCOUNT_PROVIDERS["dummy"] = {}

# --- Who is asking -------------------------------------------------------------
# Per-address rate limits and the sessions list need the visitor's address. On
# the droplet every request arrives from host nginx, which sets X-Real-IP from
# the connection itself (snippets/proxy.conf) and is the only thing that can
# reach the container. Without this, every visitor would share one address and
# one rate-limit bucket. Locally there is no proxy, so the header is not trusted.
if not LOCAL:
    ALLAUTH_TRUSTED_CLIENT_IP_HEADER = "X-Real-IP"

# --- Sessions and cookies ----------------------------------------------------
# Which Argonauth this is, when more than one runs on a machine (docker/.env). Browsers
# keep cookies per host name and ignore the port, so two instances on localhost would
# sign each other out; a named instance therefore names its cookies after itself.
# The ordinary instance keeps the ordinary names.
INSTANCE = env("ARGONAUTH_INSTANCE", "argonauth")
if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", INSTANCE):
    raise ImproperlyConfigured("ARGONAUTH_INSTANCE: lower-case letters, digits and underscores, starting with a letter")
_cookie = "" if INSTANCE == "argonauth" else f"{INSTANCE}_"
# Over https the two cookies that matter are "__Host-" cookies: a browser accepts one only
# from this exact host, over https, for the whole site. Without the prefix, a script on
# any other site under the same parent domain (the wiki, the forum, a forgotten DNS name) could plant a
# session cookie here and leave a visitor signed in to somebody else's account (audit R-14).
_host_only = "__Host-" if HTTPS else ""
SESSION_COOKIE_NAME = f"{_host_only}{_cookie}sessionid"
CSRF_FAILURE_VIEW = "accounts.views.csrf_failure"
CSRF_COOKIE_NAME = f"{_host_only}{_cookie}csrftoken"
LANGUAGE_COOKIE_NAME = f"{_cookie}language" if _cookie else "django_language"
# Says only "someone is signed in in this browser", so that a browser signed out from
# elsewhere can be told why (accounts/middleware.py, SignedOutElsewhereMiddleware)
SIGNED_IN_COOKIE_NAME = f"{_host_only}{_cookie}signed_in"
# A browser that has signed in to an account before (accounts/recognised.py); outlives sign-out
RECOGNISED_COOKIE_NAME = f"{_host_only}{_cookie}recognised"
# How long someone stays signed in without coming back, in days. The Council's other sites
# keep theirs as long (GEMP 183 days, RedBook 180), so that someone still signed in to one of
# them is not asked for a password on the way into another. Nothing sensitive leans on its
# length: a change to how an account signs in asks for the password again whatever its age.
SESSION_COOKIE_AGE = int(env("ARGONAUTH_SESSION_DAYS", "183")) * 24 * 60 * 60
# ...except staff, whose session also opens the admin: shorter (accounts/middleware.py).
STAFF_SESSION_AGE = int(env("ARGONAUTH_STAFF_SESSION_DAYS", "30")) * 24 * 60 * 60
if not 1 * 86400 <= STAFF_SESSION_AGE <= SESSION_COOKIE_AGE:
    raise ImproperlyConfigured(
        "ARGONAUTH_SESSION_DAYS and ARGONAUTH_STAFF_SESSION_DAYS are numbers of days, 1 or more, and staff no longer than everyone"
    )
# A session nobody has signed in to (someone part-way through signing in or up, or a
# stranger who pressed a "Log in with" button) is kept only this long (audit R-09)
ANONYMOUS_SESSION_AGE = 24 * 60 * 60
SESSION_SAVE_EVERY_REQUEST = True  # sliding: counted from last use
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = HTTPS
CSRF_COOKIE_SECURE = HTTPS
X_FRAME_OPTIONS = "DENY"
# Only the site's name goes out as the Referer, never a whole address: a page reached from a
# confirmation or reset page would otherwise be sent its key (W-13). Not "no-referrer", under
# which a browser posts a form as coming from nowhere and the CSRF check refuses it.
SECURE_REFERRER_POLICY = "strict-origin"
SECURE_CONTENT_TYPE_NOSNIFF = True
if HTTPS:
    # Host nginx terminates TLS and is the only thing that can reach the
    # container (published on 127.0.0.1), so its header is trusted.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SECURE_HSTS_SECONDS = 365 * 24 * 60 * 60

# --- Email -------------------------------------------------------------------
# One address for the mail server: smtp://user:password@host:587, or smtps:// for a server
# that speaks TLS from the first byte (port 465). Characters in the user name or password
# that mean something in an address (@ : / ? # %) are percent-encoded.
def _mail_server(url):
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        parts = port = None
    if (
        parts is None or parts.scheme not in ("smtp", "smtps") or not parts.hostname
        or parts.path.strip("/") or parts.query or parts.fragment
    ):
        raise ImproperlyConfigured(
            "ARGONAUTH_EMAIL_URL must look like smtp://user:password@host:587 (smtps:// for port 465), with any "
            "@ : / ? # % in the user name or password percent-encoded"
        )
    return {
        "host": parts.hostname,
        "port": port or (465 if parts.scheme == "smtps" else 587),
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
        "implicit_tls": parts.scheme == "smtps",
    }


_mail = _mail_server(env_required("ARGONAUTH_EMAIL_URL"))
EMAIL_HOST, EMAIL_PORT = _mail["host"], _mail["port"]
EMAIL_HOST_USER, EMAIL_HOST_PASSWORD = _mail["user"], _mail["password"]
EMAIL_USE_SSL = _mail["implicit_tls"]
# smtp:// upgrades the connection with STARTTLS before anything is sent. The one exception
# is a dev machine's mail catcher, which is given no password and speaks no TLS.
EMAIL_USE_TLS = not EMAIL_USE_SSL and not (LOCAL and not EMAIL_HOST_PASSWORD)
EMAIL_TIMEOUT = 15
# The sender of every email
DEFAULT_FROM_EMAIL = env_required_on_a_server(
    "ARGONAUTH_EMAIL_FROM", "Player's Council Accounts <accounts@localhost>", "Player's Council Accounts <accounts@example.org>"
)
# Where a person is told to write when something is wrong with their account: pages and
# emails name it (audit U-19, U-21, U-41). The privacy page gives the same address.
# The sender is one address, with or without a name before it: anything else and every mail
# the site sends fails, the admins' error mail included (fifth pass N5-L5-03)
from email.utils import parseaddr as _parseaddr

_sender_name, _sender = _parseaddr(DEFAULT_FROM_EMAIL, strict=True) if "\n" not in DEFAULT_FROM_EMAIL and "\r" not in DEFAULT_FROM_EMAIL else ("", "")
if (
    not _sender or "," in DEFAULT_FROM_EMAIL or not re.fullmatch(r"[^@\s<>\"',]+@[^@\s<>\"',]+", _sender)
    or DEFAULT_FROM_EMAIL.count("<") != DEFAULT_FROM_EMAIL.count(">")
):
    raise ImproperlyConfigured(
        "ARGONAUTH_EMAIL_FROM must be one address, alone or after a name: Player's Council Accounts <accounts@example.org>"
    )
CONTACT_EMAIL = env_required_on_a_server("ARGONAUTH_CONTACT_EMAIL", "accounts@localhost", "accounts@example.org")
if not re.fullmatch(r"[^@\s<>\"']+@[^@\s<>\"']+", CONTACT_EMAIL):
    raise ImproperlyConfigured("ARGONAUTH_CONTACT_EMAIL must be one plain email address, such as accounts@example.org")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
# Who is emailed when a page fails with a server error (Django's own report: the
# traceback, with passwords and keys blanked). Comma-separated; nobody if empty.
ADMINS = [("Argonauth", address.strip()) for address in env("ARGONAUTH_ERROR_EMAILS", "").split(",") if address.strip()]
# Mail is sent after the page has answered, by one thread per process (argonauth/mailout.py):
# at most this many mails wait for it at once...
MAIL_QUEUE_SIZE = 500
# ...and, when the process stops, it has this many seconds to send what is waiting (docker
# stops a container after ten).
MAIL_DRAIN_SECONDS = 5
# A send the relay refuses for now, or that cannot reach it, is tried again after each of
# these pauses (seconds) before it is given up and counted on the admin's front page
MAIL_RETRY_PAUSES = (5, 30, 120)
# Backends that send nothing over the network (memory, the console, a file): their mail is
# sent at once, as there is nothing to wait on.
MAIL_SENT_IN_PLACE = (
    "django.core.mail.backends.locmem.EmailBackend",
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
)

# --- Where To Next -------------------------------------------------------------
# The Council's sites, offered in a row on the page a person lands on after
# signing in (Ketura, 2026-11-23): one click from here into each of them. Each
# address should be the one that starts that site's own "sign in with
# Argonauth", so that someone already signed in here arrives signed in there.
# Until a site has such an address its front page will do. A site with no address (or
# "off") is not shown: none has a default, since a default would be somebody's real site.
APP_LINKS = [
    {"key": key, "label": label, "url": env(f"ARGONAUTH_APP_URL_{key.upper()}", "").strip()}
    for key, label in (("gemp", "GEMP"), ("redbook", "RedBook"), ("wiki", "LOTR-TCG Wiki"), ("forum", "PC Forum"))
]
if LOCAL and env("ARGONAUTH_APP_URL_REFERENCE", ""):
    # The stand-in app from client/reference_client.py, for trying the click-through locally
    APP_LINKS.append({"key": "reference", "label": "Reference Client", "url": env("ARGONAUTH_APP_URL_REFERENCE")})
APP_LINKS = [link for link in APP_LINKS if link["url"] and link["url"].lower() != "off"]

# --- Languages ---------------------------------------------------------------
LANGUAGE_CODE = "en"
# Each but English has a catalog a translator fills in, locale/<language>/LC_MESSAGES/django.po
# (docs/TRANSLATING.md). To add a language: a line here, then `python update_translations.py`,
# which makes its catalog.
LANGUAGES = [
    ("en", "English"),
    ("fr", "Français"),
    ("cs", "Čeština"),
    ("pl", "Polski"),
    ("pt-br", "Português (Brasil)"),
    ("es", "Español"),
    ("de", "Deutsch"),
    ("it", "Italiano"),
]
# DevLang (Ketura, 2026-11-23): on a dev machine only, and offered only to admins.
# Every sentence is the English one with ## at each end, so anything on a page
# without them is text that the translation system cannot reach. It is a complete
# language as far as Django is concerned: a real catalog, locale/xx/LC_MESSAGES/django.po
# and .mo, covering Argonauth's, allauth's and Django's sentences. Rebuilt with the
# translators' catalogs after adding or changing any text: `python update_translations.py`
# in the repository's root (needs GNU gettext).
DEVLANG = "xx"
if LOCAL:
    from django.conf.locale import LANG_INFO

    LANG_INFO[DEVLANG] = {"bidi": False, "code": DEVLANG, "name": "DevLang", "name_local": "DevLang"}
    LANGUAGES.append((DEVLANG, "DevLang"))
LOCALE_PATHS = [BASE_DIR / "locale"]
USE_I18N = True
USE_TZ = True
TIME_ZONE = "UTC"

# --- Static files ------------------------------------------------------------
# Collected into a folder that host nginx serves. On a dev box with no nginx,
# ARGONAUTH_SERVE_STATIC lets Django serve them; refused outside local mode.
STATIC_URL = "/static/"
# Each collected file also gets a copy named after its contents
# (argonauth.3f2a9c1b.css), and pages link to that one. A browser can then keep
# it for good and never re-ask, which is what stops pages flashing unstyled for
# a moment; and a changed file has a new name, so nobody is left with a stale one.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
}
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = env("ARGONAUTH_STATIC_ROOT", "/srv/static")
SERVE_STATIC = env_bool("ARGONAUTH_SERVE_STATIC")
if SERVE_STATIC and not LOCAL:
    raise ImproperlyConfigured("ARGONAUTH_SERVE_STATIC is for local development only")

# === Operations: keys, error mail, the cache, the account log ============# (One block for these, kept together: audit S-06, S-07, S-08, R-38.)

# The key that encrypts second factors (authenticator secrets, recovery-code seeds) in
# the database: accounts/mfa_adapter.py. A key of its own, so that it can be changed and
# the old one retired without signing anybody out, and so that a leaked ARGONAUTH_SECRET_KEY
# does not also open every stored second factor. Required on a server. On a dev machine it
# may be left out and a throwaway one is derived from the secret key.
if env("ARGONAUTH_MFA_KEY") is None and LOCAL:
    import hashlib as _hashlib

    SECOND_FACTOR_KEY = _hashlib.sha256(f"argonauth.local-mfa-key\0{SECRET_KEY}".encode()).hexdigest()
else:
    SECOND_FACTOR_KEY = env_required("ARGONAUTH_MFA_KEY")
    if not LOCAL and len(SECOND_FACTOR_KEY.strip()) < 50:  # sixty spaces are not a key
        raise ImproperlyConfigured("ARGONAUTH_MFA_KEY must be at least 50 characters")
    if not LOCAL and SECOND_FACTOR_KEY == SECRET_KEY:
        raise ImproperlyConfigured("ARGONAUTH_MFA_KEY must not be the same as ARGONAUTH_SECRET_KEY")
# Only while changing that key: the keys it replaces, comma-separated. They read and never
# write; `manage.py reencrypt_second_factors` moves every row onto the current key, and then
# these are removed.
SECOND_FACTOR_KEY_FALLBACKS = [k.strip() for k in env("ARGONAUTH_MFA_KEY_OLD", "").split(",") if k.strip()]
# A second factor stored in the clear is refused: anyone able to write to the database could
# otherwise plant one they know. A dev machine whose database has such rows from before
# encryption may allow them, and then run `manage.py reencrypt_second_factors` once.
SECOND_FACTOR_PLAINTEXT_ACCEPTED = env_bool("ARGONAUTH_MFA_ACCEPT_PLAINTEXT")
if SECOND_FACTOR_PLAINTEXT_ACCEPTED and not LOCAL:
    raise ImproperlyConfigured("ARGONAUTH_MFA_ACCEPT_PLAINTEXT is for local development only")

# The signing key before the current one, for a while after the signing key is changed
# (docs/OPERATIONS.md, "Changing The Signing Key"): a file beside the current key that is
# there only during the change. While it is there it is published in the key set
# (/.well-known/jwks.json) and still verifies what it signed, the ID tokens apps send back
# when someone signs out among them; it never signs anything. Tokens are always signed with
# the current key, which is given a date of issue for that (allauth signs with the latest
# issued; a key without one counts as oldest).
SIGNING_KEY_OLD_FILE = Path(env("ARGONAUTH_SIGNING_KEY_OLD_FILE", str(SIGNING_KEY_FILE.with_name("oidc_signing_key.old.pem"))))
if IDP_OIDC_PRIVATE_KEY and SIGNING_KEY_OLD_FILE.is_file():
    _old_signing_key = SIGNING_KEY_OLD_FILE.read_text()
    if _old_signing_key.strip() == IDP_OIDC_PRIVATE_KEY.strip():
        raise ImproperlyConfigured(f"{SIGNING_KEY_OLD_FILE} is the same key as {SIGNING_KEY_FILE}: make a new key first")
    # The whole previous key, as the current one is: a public key alone (or anything else)
    # here made the key set and sign-out fail with a server error instead of refusing to start
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    from cryptography.hazmat.primitives.asymmetric import rsa

    try:
        # RSA only, as the current key is: the key set and sign-out cannot use another kind (N5-L4-03)
        if not isinstance(load_pem_private_key(_old_signing_key.encode(), password=None), rsa.RSAPrivateKey):
            raise ValueError("not an RSA key")
    except Exception:  # noqa: BLE001  (ValueError, TypeError, an unsupported key: all the same here)
        raise ImproperlyConfigured(
            f"{SIGNING_KEY_OLD_FILE} is not a private key of the right kind (RSA, without a passphrase). It must be the previous "
            f"signing key file as it was (copied from {SIGNING_KEY_FILE.name} before the new key was made), "
            "or be removed (docs/OPERATIONS.md, \"Changing The Signing Key\")"
        ) from None
    IDP_OIDC_PRIVATE_KEYS = [
        {"pem": IDP_OIDC_PRIVATE_KEY, "issued_at": "2000-01-01T00:00:00+00:00"},
        {"pem": _old_signing_key},
    ]

# Mail to ADMINS about failing pages (argonauth/errormail.py): at most one mail for each
# kind of failure (the exception and the page it happened on) in this many seconds, and at
# most ERROR_MAIL_MAX_PER_INTERVAL of all kinds together. The next mail of a kind says how
# many like it were not sent. Failures that are the visitor's fault (4xx) are never mailed.
ERROR_MAIL_INTERVAL = int(env("ARGONAUTH_ERROR_MAIL_INTERVAL", str(15 * 60)))
if ERROR_MAIL_INTERVAL < 1:
    raise ImproperlyConfigured("ARGONAUTH_ERROR_MAIL_INTERVAL is a number of seconds, 1 or more")
ERROR_MAIL_MAX_PER_INTERVAL = 10
# The subject of those mails starts with this, as every mail the site sends does
EMAIL_SUBJECT_PREFIX = ACCOUNT_EMAIL_SUBJECT_PREFIX

# The cache table (argonauth/cache.py): expired rows are deleted by housekeeping, and also
# on about one write in CACHE_PURGE_EVERY, at most CACHE_PURGE_BATCH rows at a time.
CACHE_PURGE_EVERY = 200
CACHE_PURGE_BATCH = 1000

# How long a line in an account's log is kept (housekeeping). Lines that record what an
# admin did to the account are kept for as long as the account exists.
ACCOUNT_LOG_KEPT = timedelta(days=int(env("ARGONAUTH_ACCOUNT_LOG_DAYS", str(2 * 365))))
if ACCOUNT_LOG_KEPT.days < 1:
    raise ImproperlyConfigured("ARGONAUTH_ACCOUNT_LOG_DAYS is a number of days, 1 or more")

# Erasures are also noted, one line each (the time and the account's ID, nothing else),
# in a file outside the database: docker/secrets/erasures.log on the host. A restored dump
# brings erased accounts back; deploy/restore.sh reads this file to list the erasures made
# after the dump, so that they can be made again (audit S-15).
ERASURE_LIST_FILE = SIGNING_KEY_FILE.parent / "erasures.log"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"require_debug_false": {"()": "django.utils.log.RequireDebugFalse"},
                "quiet_client_errors": {"()": "argonauth.errormail.QuietClientErrors"},
                "without_secret_links": {"()": "argonauth.errormail.WithoutSecretLinks"}},
    "handlers": {
        # A refused request (4xx) is one line here, without a traceback; and the path of a
        # reset or confirmation link is blanked, as in the access log
        "console": {"class": "logging.StreamHandler", "filters": ["quiet_client_errors", "without_secret_links"]},
        # Replaces Django's own mail_admins handler: throttled, and never for a 4xx
        "mail_admins": {"level": "ERROR", "filters": ["require_debug_false"],
                        "class": "argonauth.errormail.ThrottledAdminEmailHandler"},
    },
    "loggers": {
        # Errors reach the console through the root logger, and admins through this
        "django": {"handlers": ["mail_admins"], "level": "INFO", "propagate": True},
        # A site that refuses to be told of account changes, or cannot be reached for a week
        "accounts.notices": {"handlers": ["mail_admins"], "level": "INFO", "propagate": True},
        # A stored second factor that no configured key reads (accounts/two_factor.py)
        "accounts.second_factor": {"handlers": ["mail_admins"], "level": "INFO", "propagate": True},
        # A mail that could not be sent after the page answered (argonauth/mailout.py)
        "argonauth.mailout": {"handlers": ["mail_admins"], "level": "INFO", "propagate": True},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
}
