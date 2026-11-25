"""The fourth pass's presentation leftovers (U4 and M4 write-ups): allauth's and Django's
remaining words, focus after a wrong password, the section list on a phone, the admin on a
phone.

Behaviours that live in argonauth.js or the stylesheets are tested in a real browser
(Playwright with Chrome, as in test_pass3_ux); those tests are skipped where it is missing.
"""
import re

import pytest
from django.test import Client as Browser

from allauth.account.models import EmailAddress

from tests.helpers import PASSWORD, make_user
from tests.test_pages import signed_in_browser
from tests.test_pass3_ux import DESKTOP, PHONE_320, PHONE_390, chrome, site  # noqa: F401 (fixtures)


def _text(response):
    return response.content.decode().replace("&#x27;", "'")


def _past_the_password(browser, path, data=None):
    """GET (or POST `data` to) `path`, through Confirm It's You when it is asked for."""
    response = browser.post(path, data) if data is not None else browser.get(path)
    if response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]:
        response = browser.post(response["Location"], {"password": PASSWORD})
        if data is None:
            response = browser.get(path)
    if response.status_code == 302:
        response = browser.get(response["Location"])
    return _text(response)


# --- U4-13: allauth's remaining sentences, in the site's words ---------------------------

@pytest.mark.django_db
def test_a_wrong_password_at_sign_in_is_said_plainly():
    make_user("frodo")
    by_name = _text(Browser().post("/accounts/login/", {"login": "frodo", "password": "not it"}))
    by_address = _text(Browser().post("/accounts/login/", {"login": "frodo@example.com", "password": "not it"}))
    assert "That username or password is not correct." in by_name
    assert "That email address or password is not correct." in by_address
    assert "and/or" not in by_name + by_address


@pytest.mark.django_db
def test_a_wrong_password_on_confirm_its_you_is_said_plainly():
    make_user("frodo")
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    page = _text(browser.post("/accounts/reauthenticate/", {"password": "not it"}))
    assert "That isn't your password." in page and "Incorrect password." not in page


@pytest.mark.django_db
def test_email_addresses_speaks_in_the_sites_words():
    user = make_user("frodo")
    EmailAddress.objects.create(user=user, email="second@example.com", verified=True, primary=False)
    EmailAddress.objects.create(user=user, email="third@example.com", verified=False, primary=False)
    browser = signed_in_browser(user)
    page = _text(browser.get("/accounts/email/"))
    # The waiting page's name for sending the email again, not "Re-send Verification"
    assert ">Send Again</button>" in page and "Re-send" not in page

    page = _past_the_password(browser, "/accounts/email/", {"action_primary": "", "email": "second@example.com"})
    assert "That address is now your primary address." in page and "Primary email address set." not in page

    page = _past_the_password(browser, "/accounts/email/", {"action_send": "", "email": "third@example.com"})
    assert "We've sent an email to third@example.com. Follow the link in it to confirm the address." in page
    assert "Confirmation email sent" not in page

    page = _past_the_password(browser, "/accounts/email/", {"action_add": "", "email": "frodo@example.com"})
    assert "That address is already on your account." in page

    page = _past_the_password(browser, "/accounts/email/", {"action_remove": "", "email": "third@example.com"})
    assert "third@example.com has been removed from your account." in page


@pytest.mark.django_db(transaction=True)  # allauth adds the notice once the change is committed
def test_two_factor_notices_call_it_two_factor_authentication():
    from allauth.mfa.totp.internal import auth as totp

    user = make_user("frodo")
    browser = signed_in_browser(user)
    page = _past_the_password(browser, "/accounts/2fa/totp/activate/")
    secret = re.search(r'id="authenticator_secret"[^>]*>\s*([A-Z2-7]{16,})', page) or re.search(r'value="([A-Z2-7]{16,})"', page)
    assert secret, "no authenticator key on the page"
    code = totp.format_hotp_value(totp.hotp_value(secret.group(1), next(totp.yield_hotp_counters_from_time())))
    response = browser.post("/accounts/2fa/totp/activate/", {"code": code})
    page = _text(browser.get(response["Location"]))
    assert "Two-factor authentication is on." in page and "Authenticator app" not in page


@pytest.mark.django_db
def test_the_admins_help_for_active_and_superuser_is_plain():
    from tests.test_hardening import staff_browser

    frodo = make_user("frodo")
    page = _text(staff_browser().get(f"/admin/accounts/user/{frodo.pk}/change/"))
    assert "Untick to switch the account off: they can no longer sign in." in page
    assert "Can do everything in the admin, without being given each permission." in page
    assert "Designates" not in page and "Last login" not in page and "Last sign-in" in page
