"""Milestone 3: headers, reserved names, username changes, staff, erasure, pruning."""
import io
import re
from datetime import timedelta
import pytest
from django.core import mail
from django.core.management import CommandError, call_command
from django.test import Client as Browser
from django.utils import timezone

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from accounts.models import ReservedName, User
from links.models import Link, LinkEvent
from links.services import create_link

from .helpers import PASSWORD, make_client, make_user, sign_in_app, sign_up, userinfo

pytestmark = pytest.mark.django_db


def signed_in(user):
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD}).status_code == 302
    return browser


def run(*args):
    out = io.StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


# --- Headers -----------------------------------------------------------------

@pytest.mark.parametrize("path", ["/accounts/login/", "/privacy/", "/no/such/page", "/.well-known/openid-configuration"])
def test_security_headers_on_every_response(client, path):
    response = client.get(path)
    csp = response["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "style-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp and "base-uri 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp and "*" not in csp
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Referrer-Policy"] == "strict-origin"
    assert "camera=()" in response["Permissions-Policy"]


def test_account_pages_and_tokens_are_never_cached(client):
    assert "no-store" in client.get("/accounts/login/")["Cache-Control"]
    assert "no-store" in client.get("/privacy/")["Cache-Control"]
    make_client()
    tokens = sign_in_app(make_user())
    assert "no-store" in userinfo(tokens["access_token"])["Cache-Control"]


def test_session_cookie_flags(client):
    make_user()
    response = client.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    cookie = response.cookies["sessionid"]
    assert cookie["httponly"] and cookie["samesite"] == "Lax"
    assert int(cookie["max-age"]) == 183 * 24 * 60 * 60  # six months, in step with GEMP and RedBook


# --- Reserved names ----------------------------------------------------------
# Only the fixed words, and for a while the name an account changed away from.
# Gemp's player names are not reserved (Ketura, 2026-11-22).

def test_import_reserves_the_fixed_words_and_is_repeatable():
    out = run("import_reserved_names")
    assert ReservedName.objects.get(name="admin").source == "fixed"
    count = ReservedName.objects.count()
    assert f"Reserved {count} new word(s)" in out
    assert "Reserved 0 new word(s)" in run("import_reserved_names")
    assert ReservedName.objects.count() == count


@pytest.mark.parametrize("username", ["admin", "Moderator", "archive_frodo", "Archive_x"])
def test_sign_up_refuses_reserved_names(client, username):
    run("import_reserved_names")
    response = sign_up(client, username=username)
    assert response.status_code == 200
    assert not User.objects.exists()


def test_the_name_of_a_gemp_player_can_be_registered_like_any_other(client):
    run("import_reserved_names")
    assert sign_up(client, username="BasMelis").status_code == 302
    assert User.objects.filter(username="BasMelis").exists()


def test_the_username_is_shown_but_cannot_be_changed_on_the_profile():
    frodo = make_user("frodo")
    browser = signed_in(frodo)
    page = browser.get("/").content.decode()
    assert re.search(r'<input[^>]*name="username"[^>]*disabled', page)
    response = browser.post("/", {"display_name": "Mr. Underhill", "language": "en", "username": "underhill"})
    assert response.status_code == 302
    frodo.refresh_from_db()
    assert frodo.username == "frodo" and frodo.display_name == "Mr. Underhill"
    assert not ReservedName.objects.exists()


# --- Staff and the admin -----------------------------------------------------

def test_admin_sends_the_signed_out_to_the_ordinary_sign_in_page(client):
    response = client.get("/admin/", follow=True)
    # Django's own admin login form is never shown: its address bounces on to ours
    assert [url for url, _ in response.redirect_chain] == ["/admin/login/?next=/admin/", "/accounts/login/?next=%2Fadmin%2F"]
    assert b'id="id_login"' in response.content and b'class="brand"' in response.content


def test_admin_is_closed_to_non_staff():
    response = signed_in(make_user()).get("/admin/", follow=True)
    assert response.status_code == 403


def test_staff_without_two_factor_are_sent_to_switch_it_on():
    root = make_user("root", is_staff=True, is_superuser=True)
    response = signed_in(root).get("/admin/")
    assert response.status_code == 302 and response["Location"] == "/accounts/2fa/"


def staff_browser():
    """A superuser signed in with password and two-factor code."""
    from allauth.mfa.totp.internal import auth as totp

    root = make_user("root", is_staff=True, is_superuser=True)
    secret = totp.generate_totp_secret()
    totp.TOTP.activate(root, secret)
    browser = Browser()
    response = browser.post("/accounts/login/", {"login": "root", "password": PASSWORD})
    assert "/2fa/authenticate" in response["Location"]
    assert browser.get("/admin/").status_code == 302  # the password alone is not enough
    code = totp.format_hotp_value(totp.hotp_value(secret, next(totp.yield_hotp_counters_from_time())))
    browser.post(response["Location"], {"code": code})
    return browser


def test_staff_with_two_factor_reach_the_admin():
    browser = staff_browser()
    assert browser.get("/admin/").status_code == 200
    for path in ("/admin/accounts/user/", "/admin/links/link/", "/admin/links/linkevent/", "/admin/accounts/reservedname/"):
        assert browser.get(path).status_code == 200, path


def test_admin_links_on_their_own_authority_and_unlinks_only_with_a_reason():
    browser = staff_browser()
    frodo = make_user("frodo")
    response = browser.post(
        "/admin/links/link/add/",
        {"user": str(frodo.pk), "system": "gemp", "external_id": "12345", "external_name": "Frodo", "reason": "deck names"},
    )
    assert response.status_code == 302
    link = Link.objects.get()
    assert (link.proof, link.linked_by, link.is_primary) == ("admin", "admin:root", True)

    url = f"/admin/links/link/{link.pk}/delete/"
    assert b"Reason" in browser.get(url).content
    response = browser.post(url, {"post": "yes", "reason": "  "})
    assert response.status_code == 200 and Link.objects.exists()  # no reason, no unlink
    response = browser.post(url, {"post": "yes", "reason": "Linked the wrong player by mistake"})
    assert response.status_code == 302 and response["Location"] == "/admin/links/link/"
    assert not Link.objects.exists()

    events = list(LinkEvent.objects.filter(action="admin").order_by("at", "pk").values_list("outcome", "actor", "proof"))
    assert events == [("created", "admin:root", "admin: deck names"), ("unlinked", "admin:root", "Linked the wrong player by mistake")]


def test_admin_cannot_link_an_account_someone_else_holds():
    browser = staff_browser()
    frodo, sam = make_user("frodo"), make_user("sam")
    create_link(user=sam, system="gemp", external_id="3", external_name="SamGamgee", proof="session", linked_by="gemp")
    response = browser.post(
        "/admin/links/link/add/",
        {"user": str(frodo.pk), "system": "gemp", "external_id": "3", "external_name": "SamGamgee", "reason": "deck names"},
    )
    assert response.status_code == 200 and b"already exists" in response.content
    assert Link.objects.get().user == sam


def test_unlinking_the_primary_promotes_the_next():
    browser = staff_browser()
    frodo = make_user("frodo")
    first = create_link(user=frodo, system="gemp", external_id="1", external_name="A", proof="password", linked_by="g").link
    create_link(user=frodo, system="gemp", external_id="2", external_name="B", proof="password", linked_by="g")
    browser.post(f"/admin/links/link/{first.pk}/delete/", {"post": "yes", "reason": "test"})
    assert Link.objects.get().is_primary is True


def test_links_cannot_be_edited_or_bulk_deleted_in_the_admin():
    browser = staff_browser()
    frodo = make_user("frodo")
    link = create_link(user=frodo, system="gemp", external_id="1", external_name="A", proof="password", linked_by="g").link
    browser.post(f"/admin/links/link/{link.pk}/change/", {"external_name": "Hacked"})
    browser.post("/admin/links/link/", {"action": "delete_selected", "_selected_action": [link.pk], "post": "yes"})
    link.refresh_from_db()
    assert link.external_name == "A"


# --- Erasing an account ------------------------------------------------------

def test_erase_account_removes_the_person_and_keeps_the_shell():
    make_client()
    frodo = make_user("frodo")
    sub = str(frodo.pk)
    SocialAccount.objects.create(user=frodo, provider="dummy", uid="77")
    create_link(user=frodo, system="gemp", external_id="12345", external_name="Frodo", proof="password", linked_by="g")
    tokens = sign_in_app(frodo)
    browser = signed_in(frodo)

    out = run("erase_account", "frodo@example.com", "--yes")
    assert "disabled shell with 1 link(s)" in out

    frodo.refresh_from_db()
    assert str(frodo.pk) == sub
    assert not frodo.is_active and frodo.erased_at and not frodo.has_usable_password()
    assert frodo.email == "" and "frodo" not in frodo.username.lower() and frodo.display_name == "(erased)"
    assert not EmailAddress.objects.exists() and not SocialAccount.objects.exists()

    # Signed out everywhere, and cannot come back by any route
    assert browser.get("/").status_code == 302
    assert userinfo(tokens["access_token"]).status_code in (401, 403)
    assert "_auth_user_id" not in Browser().post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).client.session

    # The link stays, so the Gemp account cannot be claimed by someone else
    sam = make_user("sam")
    result = create_link(user=sam, system="gemp", external_id="12345", external_name="Frodo", proof="password", linked_by="g")
    assert result.outcome == "conflict"

    # The address and the names are free again
    assert sign_up(Browser(), username="frodo", email="frodo@example.com").status_code == 302


def test_erase_account_needs_exactly_one_match_and_refuses_twice():
    make_user("frodo")
    with pytest.raises(CommandError):
        run("erase_account", "nobody", "--yes")
    run("erase_account", "frodo", "--yes")
    with pytest.raises(CommandError):
        run("erase_account", str(User.objects.get().pk), "--yes")


# --- Pruning -----------------------------------------------------------------

def test_prune_unverified_deletes_only_stale_unverified_accounts(client):
    sign_up(client, username="stale", email="stale@example.com")
    sign_up(Browser(), username="fresh", email="fresh@example.com")
    verified = make_user("verified")
    staff = User.objects.create_user(username="staff", email="s@example.com", password=PASSWORD, display_name="s", is_staff=True)
    old = timezone.now() - timedelta(days=8)
    User.objects.exclude(username="fresh").update(date_joined=old)

    assert "would delete 1" in run("prune_unverified", "--dry-run")
    assert User.objects.count() == 4
    assert "deleted 1" in run("prune_unverified")
    assert set(User.objects.values_list("username", flat=True)) == {"fresh", "verified", "staff"}
    assert verified.emailaddress_set.exists() and staff.pk


def test_a_pruned_name_and_address_can_be_registered_again(client):
    sign_up(client, username="Frodo", email="frodo@example.com")
    User.objects.update(date_joined=timezone.now() - timedelta(days=8))
    run("prune_unverified")
    from django.core.cache import cache

    cache.clear()
    mail.outbox.clear()
    assert sign_up(Browser(), username="Frodo", email="frodo@example.com").status_code == 302
    assert User.objects.count() == 1 and len(mail.outbox) == 1


# --- Who is asking -----------------------------------------------------------

def test_behind_nginx_each_visitor_has_their_own_rate_limit_bucket(settings):
    """On a server all requests come from host nginx; the visitor is in X-Real-IP."""
    settings.ALLAUTH_TRUSTED_CLIENT_IP_HEADER = "X-Real-IP"
    settings.ACCOUNT_RATE_LIMITS = {"login": "3/m/ip"}
    make_user()

    def attempt(ip, **extra):
        return Browser().post(
            "/accounts/login/", {"login": "frodo", "password": "wrong"}, HTTP_X_REAL_IP=ip, **extra
        ).status_code

    assert [attempt("203.0.113.1") for _ in range(5)] == [200, 200, 200, 429, 429]
    # A different visitor is unaffected...
    assert attempt("203.0.113.2") == 200
    # ...and the first cannot escape by claiming to be forwarded from elsewhere
    assert attempt("203.0.113.1", HTTP_X_FORWARDED_FOR="198.51.100.9") == 429


def test_without_a_proxy_the_header_is_not_believed(settings):
    assert not hasattr(settings, "ALLAUTH_TRUSTED_CLIENT_IP_HEADER") or settings.LOCAL is False
    settings.ACCOUNT_RATE_LIMITS = {"login": "3/m/ip"}
    make_user()
    statuses = [
        Browser().post("/accounts/login/", {"login": "frodo", "password": "wrong"}, HTTP_X_REAL_IP=f"203.0.113.{n}").status_code
        for n in range(5)
    ]
    assert statuses == [200, 200, 200, 429, 429]  # pretending to be five visitors does not help


def test_production_settings_trust_x_real_ip():
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = {
        "PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings",
        "ARGONAUTH_SITE_URL": "https://auth.example.org", "ARGONAUTH_SECRET_KEY": "x" * 64,
        "ARGONAUTH_MFA_KEY": "m" * 64, "ARGONAUTH_DB_PASSWORD": "pw", "ARGONAUTH_EMAIL_URL": "smtp://smtp.example.com",
        "ARGONAUTH_EMAIL_FROM": "Accounts <accounts@example.org>", "ARGONAUTH_CONTACT_EMAIL": "accounts@example.org",
    }
    code = "import django; from django.conf import settings as s; django.setup(); print(s.ALLAUTH_TRUSTED_CLIENT_IP_HEADER)"
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=Path(__file__).resolve().parent.parent / "app", env=env,
        capture_output=True, text=True,
    )
    assert result.stdout.strip() == "X-Real-IP", result.stderr


# --- The first admin ---------------------------------------------------------

def test_create_admin_makes_an_account_that_can_sign_in_but_not_yet_open_the_admin():
    run("create_admin", "gandalf", "Gandalf@Example.com", "--password", PASSWORD)
    user = User.objects.get(username="gandalf")
    assert user.is_staff and user.is_superuser
    assert user.emailaddress_set.filter(email="gandalf@example.com", verified=True, primary=True).exists()
    browser = signed_in(user)
    assert browser.get("/").status_code == 200
    assert browser.get("/admin/")["Location"] == "/accounts/2fa/"


@pytest.mark.parametrize(
    "args",
    [
        ("ab", "a@example.com"),                 # username too short
        ("has space", "a@example.com"),
        ("gandalf", "a@example.com", "short"),    # password too short
        ("frodo", "new@example.com"),            # username taken
        ("gandalf", "frodo@example.com"),         # address taken
    ],
)
def test_create_admin_applies_the_same_rules_as_everyone(args):
    make_user("frodo")
    username, email, *rest = args
    with pytest.raises(CommandError):
        run("create_admin", username, email, "--password", rest[0] if rest else PASSWORD)
    assert not User.objects.filter(is_staff=True).exists()


def test_a_held_username_is_free_again_once_the_hold_lapses(client):
    """USR-04: nobody else can take a just-vacated name for 30 days; after that anyone can."""
    from django.utils import timezone

    from accounts.reserved import hold_previous_username

    strider = make_user("Strider")
    hold_previous_username(strider, "frodo")
    held = ReservedName.objects.get(name="frodo")
    assert timedelta(days=29) < held.expires_at - timezone.now() <= timedelta(days=30)
    assert sign_up(client, username="Frodo").status_code == 200 and User.objects.count() == 1

    ReservedName.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
    assert sign_up(client, username="Frodo", email="new@example.com").status_code == 302
    assert User.objects.filter(username="Frodo").exists()
