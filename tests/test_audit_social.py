"""The 2026-11-23 audit: social logins and whose an email address is (R-04, R-05, R-07,
R-23, R-31, R-32)."""
import re

import pytest
from django.core import mail
from django.core.cache import cache
from django.test import Client as Browser

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from accounts.models import User

from .helpers import PASSWORD, dummy_login, make_user, sign_up

pytestmark = pytest.mark.django_db
PAGE = "/accounts/connect-existing/"
NEW = "the owner chose this pass phrase"


def code():
    return re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)


def link(pattern):
    return re.search(pattern, mail.outbox[-1].body).group(0)


def who(browser):
    return browser.session.get("_auth_user_id")


# --- R-04: the connect code -------------------------------------------------------------

def test_a_code_sent_for_one_account_is_no_use_on_anothers_page():
    make_user("mallory", "Mallory")
    victim = make_user("frodo")
    browser = Browser()
    assert dummy_login(browser, 1, "mallory@example.com")["Location"] == PAGE
    browser.post(PAGE, {"action": "send_code"})
    mallorys = code()
    # The same browser now holds a login pointing at frodo's account
    assert dummy_login(browser, 2, "frodo@example.com")["Location"] == PAGE
    page = browser.post(PAGE, {"action": "code", "code-code": mallorys}, follow=True)
    assert who(browser) is None and not SocialAccount.objects.filter(user=victim).exists()
    assert "expired" in page.content.decode()  # there is no code for this page at all


def test_a_code_does_not_outlive_the_held_login():
    from accounts import codes, connect_existing

    assert codes.LIFETIME <= connect_existing.LIFETIME


# --- R-05: an address somebody typed is not theirs ------------------------------------------

def attacker_with_a_login_who_typed(email):
    browser = Browser()
    form = dummy_login(browser, 5, "attacker@example.com")
    browser.post(form["Location"], {"username": "mallory", "display_name": "Frodo", "email": email})
    assert who(browser)
    return User.objects.get(username="mallory")


def test_typing_someones_address_at_social_sign_up_neither_blocks_them_nor_catches_their_reset():
    mallory = attacker_with_a_login_who_typed("frodo@example.com")
    assert not EmailAddress.objects.filter(user=mallory, email="frodo@example.com", verified=True).exists()
    mail.outbox.clear()

    # A reset for that address goes nowhere near the attacker's account...
    victim = Browser()
    victim.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    assert not [m for m in mail.outbox if "/password/reset/key/" in m.body]
    # ...and the owner simply registers
    mail.outbox.clear()
    cache.clear()
    sign_up(victim, username="frodo", email="frodo@example.com")
    assert "Confirm" in mail.outbox[-1].subject and mail.outbox[-1].to == ["frodo@example.com"]
    victim.post(link(r"https?://\S+/accounts/confirm-email/\S+"))
    frodo = User.objects.get(username="frodo")
    assert frodo != mallory and EmailAddress.objects.get(email="frodo@example.com", verified=True).user == frodo
    victim.post("/accounts/login/", {"login": "frodo@example.com", "password": PASSWORD})
    assert who(victim) == str(frodo.pk)

    # The attacker's login opens the attacker's account and nothing else
    again = Browser()
    dummy_login(again, 5, "attacker@example.com")
    assert who(again) == str(mallory.pk)


def test_the_same_through_the_email_addresses_page():
    mallory = make_user("mallory", "Mallory")
    SocialAccount.objects.create(user=mallory, provider="dummy", uid="5")
    EmailAddress.objects.create(user=mallory, email="frodo@example.com", verified=False, primary=False)
    Browser().post("/accounts/password/reset/", {"email": "frodo@example.com"})
    assert not [m for m in mail.outbox if "/password/reset/key/" in m.body]
    # A sign-in by that address is not a sign-in to mallory's account either
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo@example.com", "password": PASSWORD})
    assert who(browser) is None


def test_a_sign_up_still_waiting_to_be_verified_can_have_its_password_reset(client):
    sign_up(client)
    cache.clear()
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    page = client.get(link(r"https?://\S+/accounts/password/reset/key/\S+"), follow=True)
    assert client.post(page.redirect_chain[-1][0], {"password1": NEW, "password2": NEW}).status_code == 302


def test_a_verified_address_is_still_taken(client):
    make_user()
    sign_up(client, username="Sam", email="Frodo@Example.com")
    assert User.objects.count() == 1 and "already" in mail.outbox[-1].subject.lower()


# --- R-07: look-alike addresses ----------------------------------------------------------------

@pytest.mark.parametrize("lookalike", ["frodo@exämple.com", "frödo@example.com", "frodo@examplé.com", "ſam@example.com"])
def test_an_address_the_database_merely_sorts_as_equal_is_a_different_address(lookalike):
    """Only shows on MariaDB, whose comparison ignores accents; the suite runs there too."""
    from accounts import emails

    make_user("frodo")
    make_user("sam", "Sam")
    assert emails.verified_owner(lookalike) is None and emails.accounts_for_sign_in(lookalike) == []
    assert emails.verified_owner("FRODO@example.com").user.username == "frodo"
    assert dummy_login(Browser(), 2, lookalike)["Location"] != PAGE


def test_the_owner_of_an_address_can_verify_it_after_someone_verified_a_look_alike(client):
    """MariaDB only in effect: there the two addresses used to collide in the unique index."""
    mallory = make_user("mallory", "Mallory")
    EmailAddress.objects.create(user=mallory, email="frodo@gmäil.com", verified=True, primary=False)
    assert sign_up(client, username="Frodo", email="frodo@gmail.com").status_code == 302
    assert client.post(link(r"https?://\S+/accounts/confirm-email/\S+")).status_code == 302
    assert EmailAddress.objects.get(email="frodo@gmail.com").verified
    # The rule itself still holds: one verified owner per address
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        EmailAddress.objects.create(user=mallory, email="frodo@gmail.com", verified=True, primary=False)


# --- R-23, R-31, R-32: providers ------------------------------------------------------------------

@pytest.mark.parametrize("path", [
    "/accounts/discord/login/", "/accounts/google/login/", "/accounts/discord/login/callback/",
    "/accounts/google/login/callback/", "/accounts/google/login/token/",
])
def test_a_provider_that_is_not_set_up_is_a_404_not_a_server_error(path):
    browser = Browser(raise_request_exception=False)
    assert browser.get(path).status_code == 404 and browser.post(path).status_code in (404, 403)


def test_googles_one_tap_address_does_not_exist_even_when_google_is_set_up(settings):
    settings.SOCIALACCOUNT_PROVIDERS = {**settings.SOCIALACCOUNT_PROVIDERS, "google": {"APPS": [{"client_id": "g", "secret": "s"}]}}
    assert Browser().post("/accounts/google/login/token/", {"credential": "x"}).status_code == 404


def test_pkce_is_used_toward_discord_and_google():
    import subprocess
    import sys

    from django.conf import settings

    env = {"PATH": "/usr/bin:/bin", "DJANGO_SETTINGS_MODULE": "argonauth.settings", "ARGONAUTH_LOCAL": "1",
           "ARGONAUTH_SITE_URL": "http://localhost", "ARGONAUTH_SECRET_KEY": "x", "ARGONAUTH_DB_ENGINE": "sqlite",
           "ARGONAUTH_EMAIL_URL": "smtp://unused", "DISCORD_CLIENT_ID": "d", "DISCORD_CLIENT_SECRET": "s",
           "GOOGLE_CLIENT_ID": "g", "GOOGLE_CLIENT_SECRET": "s"}
    out = subprocess.run(
        [sys.executable, "-c", "from argonauth import settings as s; print([p['OAUTH_PKCE_ENABLED'] for p in s.SOCIALACCOUNT_PROVIDERS.values()])"],
        cwd=settings.BASE_DIR, env=env, capture_output=True, text=True, check=True,
    )
    assert out.stdout.strip() == "[True, True]"
