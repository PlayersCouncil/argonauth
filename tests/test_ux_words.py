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


# --- U-21: the password reset pages ----------------------------------------------------------

def test_the_reset_page_names_the_address_to_write_to_and_has_the_way_back():
    page = Browser().get("/accounts/password/reset/").content.decode()
    assert "contact us" not in page
    assert 'Write to <a href="mailto:accounts@lotrtcgpc.net" translate="no">accounts@lotrtcgpc.net</a>' in page
    assert 'href="/accounts/signup/"' in page and "Back to Sign In" in page


def test_the_reset_sent_page_names_the_address_to_write_to():
    make_user()
    browser = Browser()
    page = browser.post("/accounts/password/reset/", {"email": "frodo@example.com"}, follow=True).content.decode()
    assert "Nothing after a few minutes? Write to" in page and "contact us" not in page
    assert "Back to Sign In" in page


def test_a_used_reset_link_says_so_in_plain_words():
    import re

    make_user()
    browser = Browser()
    browser.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+/accounts/password/reset/key/\S+", mail.outbox[-1].body).group(0)
    form = browser.get(link, follow=True)
    browser.post(form.wsgi_request.path, {"password1": "a new and different one", "password2": "a new and different one"})
    page = Browser().get(link, follow=True).content.decode()
    assert "Bad Token" not in page
    assert "<h1>This Link Has Already Been Used or Has Expired</h1>" in page
    assert 'href="/accounts/password/reset/">Send a New Link</a>' in page


# --- U-28: "Please reauthenticate to safeguard your account" ----------------------------------

def test_entering_the_password_again_is_asked_in_plain_words_with_the_side_list_kept():
    browser, _ = signed_in()
    page = browser.post("/accounts/email/", {"action_add": "", "email": "sam@example.com"}, follow=True).content.decode()
    assert "reauthenticate" not in page.lower().replace("/accounts/reauthenticate/", "")
    assert "<h1>Confirm It's You</h1>" in page
    assert "Enter your password again to continue." in page
    assert '<nav class="side"' in page


def test_an_account_without_a_password_is_told_the_code_is_how_to_set_one():
    user = make_user()
    user.set_unusable_password()
    user.save()
    browser = Browser()
    browser.force_login(user)
    page = browser.get("/accounts/password/change/", follow=True).content.decode()
    assert "Your account has no password yet. To set one, we first email you a code, to check it's you." in page
    assert ">Send the code to<" in page and "Recipient" not in page
    assert "Email Me a Code" in page


def test_on_the_way_to_an_app_the_check_stays_in_the_entrance_layout():
    from .helpers import authorize, make_client

    from .test_audit_oidc import follow_to_reauthentication, signed_in_twenty_days_ago

    make_client()
    browser, _ = signed_in_twenty_days_ago()
    response, _ = authorize(browser, prompt="login")
    address, _ = follow_to_reauthentication(browser, response)
    page = browser.get(address).content.decode()
    assert "<h1>Confirm It's You</h1>" in page
    assert '<nav class="side"' not in page and 'class="gate"' in page
