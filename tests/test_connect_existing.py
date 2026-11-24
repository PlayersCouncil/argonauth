"""A social login whose email belongs to an existing account (mellon-plan 01)."""
import re

import pytest
from django.core import mail
from django.test import Client as Browser

from allauth.socialaccount.models import SocialAccount

from accounts import connect_existing
from accounts.models import User

from .helpers import PASSWORD, authorize, code_from, dummy_login, make_client, make_user

pytestmark = pytest.mark.django_db

PAGE = "/accounts/connect-existing/"


def signed_in(browser):
    return browser.session.get("_auth_user_id")


@pytest.fixture
def frodo():
    return make_user()


@pytest.fixture
def held(frodo):
    """A browser that has just finished a Dummy login as frodo's address."""
    browser = Browser()
    response = dummy_login(browser, 77, "frodo@example.com")
    assert response.status_code == 302 and response["Location"] == PAGE
    mail.outbox.clear()
    return browser


def test_never_signed_in_on_the_strength_of_the_email(held, frodo):
    assert not signed_in(held)
    assert not SocialAccount.objects.exists()
    page = held.get(PAGE)
    assert page.status_code == 200
    assert b"frodo@example.com" in page.content and b"Connect With My Password" in page.content


def test_address_match_ignores_case(frodo):
    browser = Browser()
    assert dummy_login(browser, 77, "FRODO@Example.com")["Location"] == PAGE


def test_correct_password_connects_and_signs_in(held, frodo):
    response = held.post(PAGE, {"action": "password", "pw-password": PASSWORD})
    assert response.status_code == 302
    assert signed_in(held) == str(frodo.pk)
    account = SocialAccount.objects.get()
    assert (account.user, account.provider, account.uid) == (frodo, "dummy", "77")
    # The usual "a login method was connected" security email
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["frodo@example.com"]
    assert connect_existing.SESSION_KEY not in held.session


def test_afterwards_the_provider_signs_straight_in_to_the_same_account(held, frodo):
    held.post(PAGE, {"action": "password", "pw-password": PASSWORD})
    again = Browser()
    response = dummy_login(again, 77, "frodo@example.com")
    assert response.status_code == 302 and response["Location"] != PAGE
    assert signed_in(again) == str(frodo.pk)
    assert User.objects.count() == 1


def test_wrong_password_connects_nothing(held, frodo):
    response = held.post(PAGE, {"action": "password", "pw-password": "not the password"})
    assert response.status_code == 200
    assert not signed_in(held)
    assert not SocialAccount.objects.exists()
    assert not mail.outbox


def test_another_accounts_password_connects_nothing(held, frodo):
    sam = make_user("sam", "Samwise")
    sam.set_password("sams own long password")
    sam.save()
    held.post(PAGE, {"action": "password", "pw-password": "sams own long password"})
    assert not signed_in(held) and not SocialAccount.objects.exists()


def test_password_tries_count_against_the_sign_in_limit(held, frodo, settings):
    for _ in range(12):
        response = held.post(PAGE, {"action": "password", "pw-password": "guess"})
    assert b"Too many wrong passwords" in response.content
    # ...and the right password is now refused too, here and on the sign-in page
    held.post(PAGE, {"action": "password", "pw-password": PASSWORD})
    assert not signed_in(held) and not SocialAccount.objects.exists()


def _emailed_code():
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["frodo@example.com"]
    return re.search(r"\b(\d{6})\b", mail.outbox[0].body).group(1)


def test_emailed_code_connects_and_signs_in(held, frodo):
    response = held.post(PAGE, {"action": "send_code"})
    assert response.status_code == 302
    code = _emailed_code()
    mail.outbox.clear()
    assert b"Code from the email" in held.get(PAGE).content
    held.post(PAGE, {"action": "code", "code-code": code})
    assert signed_in(held) == str(frodo.pk)
    assert SocialAccount.objects.get().user == frodo


def test_code_goes_to_the_accounts_own_address_not_the_providers(frodo):
    browser = Browser()
    dummy_login(browser, 77, "FRODO@EXAMPLE.COM")
    mail.outbox.clear()
    browser.post(PAGE, {"action": "send_code"})
    assert mail.outbox[0].to == ["frodo@example.com"]


def test_wrong_code_connects_nothing_and_five_wrong_tries_kill_the_code(held, frodo):
    held.post(PAGE, {"action": "send_code"})
    code = _emailed_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        held.post(PAGE, {"action": "code", "code-code": wrong})
    held.post(PAGE, {"action": "code", "code-code": code})
    assert not signed_in(held) and not SocialAccount.objects.exists()


def test_code_emails_are_limited(held, frodo):
    for _ in range(5):
        held.post(PAGE, {"action": "send_code"})
    assert len(mail.outbox) == 3


def test_a_code_is_worthless_in_another_browser(held, frodo):
    held.post(PAGE, {"action": "send_code"})
    code = _emailed_code()
    other = Browser()
    dummy_login(other, 99, "frodo@example.com")
    other.post(PAGE, {"action": "code", "code-code": code})
    assert not signed_in(other) and not SocialAccount.objects.exists()


def test_signing_in_with_an_already_connected_login_connects_the_new_one(frodo):
    SocialAccount.objects.create(user=frodo, provider="dummy", uid="1")
    browser = Browser()
    assert dummy_login(browser, 77, "frodo@example.com")["Location"] == PAGE
    assert b"Sign in with Dummy to connect Dummy" in browser.get(PAGE).content
    dummy_login(browser, 1, "frodo@example.com")
    assert signed_in(browser) == str(frodo.pk)
    assert set(SocialAccount.objects.filter(user=frodo).values_list("uid", flat=True)) == {"1", "77"}


def test_signing_in_as_someone_else_drops_the_held_login(held, frodo):
    sam = make_user("sam", "Samwise")
    held.post("/accounts/login/", {"login": "sam", "password": PASSWORD})
    assert signed_in(held) == str(sam.pk)
    assert not SocialAccount.objects.exists()
    assert connect_existing.SESSION_KEY not in held.session


def test_the_held_login_expires(held, frodo):
    session = held.session
    pending = session[connect_existing.SESSION_KEY]
    pending["at"] -= connect_existing.LIFETIME + 1
    session[connect_existing.SESSION_KEY] = pending
    session.save()
    response = held.post(PAGE, {"action": "password", "pw-password": PASSWORD})
    assert response.status_code == 302 and response["Location"] == "/accounts/login/"
    assert not signed_in(held) and not SocialAccount.objects.exists()


def test_cancel_drops_the_held_login(held, frodo):
    held.post(PAGE, {"action": "cancel"})
    assert connect_existing.SESSION_KEY not in held.session
    held.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert not SocialAccount.objects.exists()


def test_the_page_is_nothing_without_a_held_login(frodo):
    browser = Browser()
    assert browser.get(PAGE).status_code == 302
    assert browser.post(PAGE, {"action": "password", "pw-password": PASSWORD}).status_code == 302
    assert not signed_in(browser)


def test_unverified_provider_email_is_never_offered_the_named_page(frodo):
    browser = Browser()
    response = dummy_login(browser, 77, "frodo@example.com", verified=False)
    assert response["Location"] != PAGE
    assert connect_existing.SESSION_KEY not in browser.session
    # It goes to the ordinary sign-up form, which gives nothing away about the address
    page = browser.get(response["Location"])
    assert b"already" not in page.content.lower()
    assert not signed_in(browser)


def test_unverified_address_on_the_account_side_does_not_count(frodo):
    frodo.emailaddress_set.update(verified=False)
    browser = Browser()
    assert dummy_login(browser, 77, "frodo@example.com")["Location"] != PAGE


def test_disabled_account_is_not_offered(frodo):
    frodo.is_active = False
    frodo.save()
    browser = Browser()
    assert dummy_login(browser, 77, "frodo@example.com")["Location"] != PAGE


def test_new_address_goes_to_sign_up_as_before():
    browser = Browser()
    response = dummy_login(browser, 5, "merry@example.com")
    assert response["Location"] == "/accounts/3rdparty/signup/"


def test_two_factor_still_stands_between_the_password_and_the_connection(held, frodo):
    from allauth.mfa.models import Authenticator
    from allauth.mfa.totp.internal import auth as totp

    secret = totp.generate_totp_secret()
    totp.TOTP.activate(frodo, secret)
    response = held.post(PAGE, {"action": "password", "pw-password": PASSWORD})
    assert response.status_code == 302 and "/2fa/authenticate" in response["Location"]
    assert not signed_in(held)
    assert not SocialAccount.objects.exists()  # not connected until the second step passes

    code = totp.format_hotp_value(totp.hotp_value(secret, totp.yield_hotp_counters_from_time().__next__()))
    held.post(response["Location"], {"code": code})
    assert signed_in(held) == str(frodo.pk)
    assert SocialAccount.objects.get().user == frodo
    assert Authenticator.objects.filter(user=frodo).exists()


def test_app_login_through_the_whole_thing_lands_back_at_the_app(frodo):
    """App -> Argonauth sign-in page -> Dummy -> "you already have an account" -> password -> app."""
    make_client()
    browser = Browser()
    response, verifier = authorize(browser)
    login_page = response["Location"]
    next_url = login_page.split("next=", 1)[1]
    from urllib.parse import unquote

    response = dummy_login(browser, 77, "frodo@example.com", next_url=unquote(next_url))
    assert response["Location"] == PAGE
    response = browser.post(PAGE, {"action": "password", "pw-password": PASSWORD})
    assert "/identity/o/authorize" in response["Location"]
    code_from(browser.get(response["Location"]))
    assert SocialAccount.objects.get().user == frodo
