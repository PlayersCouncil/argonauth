"""The audit's wording findings (audit/findings/U.md): what a person reads, in plain words."""
import pytest
from django.core import mail
from django.test import Client as Browser

from .helpers import PASSWORD, make_user

pytestmark = pytest.mark.django_db


def signed_in(username="frodo"):
    user = make_user(username)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": username, "password": PASSWORD}).status_code == 302
    return browser, user


def unverified(username="frodo"):
    user = make_user(username)
    user.emailaddress_set.update(verified=False)
    return user


# --- U-16: signing in before verifying ------------------------------------------------------

def test_signing_in_before_verifying_says_why_and_that_the_link_went_again():
    unverified()
    browser = Browser()
    page = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert "You can&#x27;t sign in until your email address is confirmed, so we&#x27;ve sent you the link again." in page
    assert len(mail.outbox) == 1


def test_signing_in_again_within_the_minute_does_not_claim_a_fresh_link():
    unverified()
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True)
    page = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert len(mail.outbox) == 1
    assert "Follow the link in the email we sent you." in page and "sent you the link again" not in page


def test_registering_says_nothing_about_signing_in():
    from .helpers import sign_up

    browser = Browser()
    sign_up(browser)
    assert "You can&#x27;t sign in" not in browser.get("/accounts/confirm-email/").content.decode()


# --- U-19: an account an admin has switched off ---------------------------------------------

def test_a_switched_off_account_is_told_why_whom_to_write_to_and_the_way_back():
    user = make_user()
    user.is_active = False
    user.save()
    page = Browser().post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert "This account has been switched off by a Council admin, so you can't sign in with it." in page
    assert 'href="mailto:accounts@lotrtcgpc.net"' in page
    assert 'href="/accounts/login/"' in page and 'href="/accounts/signup/"' in page
