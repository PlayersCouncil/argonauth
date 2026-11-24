"""The 2026-11-23 audit's user-experience findings (X-02 onward; X-01 is tests/test_signup_timing.py)."""
import re

import pytest
from django.core import mail
from django.test import Client as Browser

from .helpers import PASSWORD, make_user

pytestmark = pytest.mark.django_db


def signed_in(username="frodo"):
    make_user(username)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": username, "password": PASSWORD}).status_code == 302
    return browser


def past_the_password(browser, path):
    page = browser.get(path)
    if page.status_code == 302 and "/reauthenticate/" in page["Location"]:
        assert browser.post(page["Location"], {"password": PASSWORD})["Location"] == path
        page = browser.get(path)
    return page.content.decode()


# --- X-02: two-factor on the phone that holds the app -------------------------------------------

def test_the_authenticator_page_can_be_finished_on_the_phone_itself():
    page = past_the_password(signed_in(), "/accounts/2fa/totp/activate/")
    link = re.search(r'<a class="button secondary" id="authenticator_link" href="([^"]+)"', page).group(1)
    box = re.search(r'<textarea[^>]*id="authenticator_secret"[^>]*>([A-Z2-7]{32})</textarea>', page)
    # A link the phone hands to the authenticator app, for the same key as the QR code
    assert link.startswith("otpauth://totp/") and f"secret={box.group(1)}" in link
    # The key in a box that wraps (all 32 characters visible) and can be selected: not disabled
    assert "readonly" in box.group(0) and "disabled" not in box.group(0)


# --- X-03: registering on the way into an app --------------------------------------------------

def register_on_the_way_into_an_app():
    from urllib.parse import parse_qs, urlsplit

    from .helpers import authorize, make_client, sign_up, verification_link

    make_client()
    browser = Browser()
    to_sign_in, _ = authorize(browser)
    request = parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]
    # The Register tab on that page keeps the app's request
    tab = re.search(r'href="(/accounts/signup/\?next=[^"]+)"', browser.get(to_sign_in["Location"]).content.decode()).group(1)
    assert sign_up(browser, next=request).status_code == 302 and tab
    return browser, request, verification_link()


def test_confirming_in_the_browser_that_registered_signs_in_and_carries_on_to_the_app():
    browser, request, link = register_on_the_way_into_an_app()
    done = browser.post(link)
    assert done["Location"] == request and "_auth_user_id" in browser.session
    assert "code=" in browser.get(request)["Location"]  # and the app gets its sign-in


def test_confirming_anywhere_else_verifies_and_signs_nobody_in():
    browser, request, link = register_on_the_way_into_an_app()
    phone = Browser()
    done = phone.post(link)
    assert done["Location"] == "/accounts/login/" and "_auth_user_id" not in phone.session
    # The tab that registered stops waiting, and sends the person on by way of the sign-in page
    for moved in (browser.get("/accounts/confirm-email/"), browser.post("/accounts/confirm-email/send-again/")):
        assert moved.status_code == 302 and moved["Location"].startswith("/accounts/login/?next=")
        break
    sign_in = moved["Location"]
    assert "verified" in browser.get(sign_in).content.decode()
    assert browser.post(sign_in, {"login": "Frodo", "password": PASSWORD, "next": request})["Location"] == request
    assert not mail.outbox[1:]  # nothing further was mailed


def test_the_waiting_page_offers_the_way_on_for_someone_who_used_another_device():
    browser, request, _ = register_on_the_way_into_an_app()
    page = browser.get("/accounts/confirm-email/").content.decode()
    assert re.search(r'Opened the link on another device\?\s*<a href="/accounts/login/\?next=[^"]+">Sign in here</a>', page)


# --- X-05: a form from a page that has gone out of date ---------------------------------------------

def strict():
    return Browser(enforce_csrf_checks=True)


def test_a_stale_form_gets_the_sites_own_page_with_a_way_back():
    page = strict().post("/accounts/signup/?next=/somewhere", {"username": "x"})
    html = page.content.decode()
    assert page.status_code == 403 and "That page was out of date" in html and "Nothing was changed" in html
    assert 'href="/accounts/signup/?next=/somewhere"' in html and "argonauth.css" in html
    assert "CSRF" not in html


def test_a_second_tabs_sign_in_form_just_carries_on_when_the_person_is_already_signed_in():
    browser = strict()
    browser.force_login(make_user())
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"] == "/"
    going = browser.post("/accounts/login/?next=/accounts/email/", {"login": "frodo", "password": PASSWORD})
    assert going["Location"] == "/accounts/email/"
    # Never to another site, whatever the stale form says
    assert browser.post("/accounts/login/?next=https://evil.example/", {"login": "x"})["Location"] == "/"
    # And only the sign-in form: any other stale form is refused, signed in or not
    assert browser.post("/accounts/password/change/", {"oldpassword": "x"}).status_code == 403


# --- R-22: a verification link opened while someone else is signed in ---------------------------------

def test_opening_another_accounts_verification_link_signs_nobody_out_until_confirm_is_pressed(client):
    from allauth.account.models import EmailAddress

    from .helpers import sign_up, verification_link

    sign_up(client)
    link = verification_link()
    sam = signed_in("sam")
    page = sam.get(link).content.decode()
    assert "_auth_user_id" in sam.session  # merely looking changed nothing
    assert "signed in as <strong>sam</strong>" in page and "will sign sam out here" in page
    assert not EmailAddress.objects.get(email="frodo@example.com").verified
    sam.post(link)
    assert EmailAddress.objects.get(email="frodo@example.com").verified and "_auth_user_id" not in sam.session


def test_ones_own_link_says_nothing_about_signing_out(client):
    from .helpers import sign_up, verification_link

    sign_up(client)
    page = client.get(verification_link()).content.decode()
    assert "Is <strong>frodo@example.com</strong> an email address of the PC account <strong>Frodo</strong>?" in page
    assert "sign" not in page.split("<main", 1)[1].split("</main>")[0].lower().replace("design", "")


def test_a_link_opened_a_second_time_says_what_to_do(client):
    from .helpers import sign_up, verification_link

    sign_up(client)
    link = verification_link()
    client.post(link)
    page = Browser().get(link).content.decode()
    assert "already been used, or has expired" in page and 'href="/accounts/login/"' in page


# --- U-04, U-17, M-11: forms ---------------------------------------------------------------------------

def every_reference_lands(html):
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    wanted = [token for value in re.findall(r'aria-describedby="([^"]+)"', html) for token in value.split()]
    return wanted, [token for token in wanted if token not in ids]


def test_every_fields_error_and_help_text_is_the_one_its_input_points_to(client):
    page = client.post("/accounts/signup/", {"username": "!!", "email": "nope", "password1": "a", "password2": "b"}).content.decode()
    wanted, missing = every_reference_lands(page)
    assert {"id_username_error", "id_email_error"} <= set(wanted) and not missing
    client.force_login(make_user())
    for path, form in (("/", {"display_name": "", "language": "en"}), ("/accounts/password/change/", {"oldpassword": "x", "password1": "a", "password2": "b"})):
        wanted, missing = every_reference_lands(client.post(path, form, follow=True).content.decode())
        assert wanted and not missing, (path, missing)


def test_the_lockout_says_how_long_and_what_else_to_do(settings):
    make_user()
    for seconds, said in ((300, "Wait 5 minutes"), (20, "Wait 20 seconds"), (60, "Wait 1 minute ")):
        settings.LOCKOUT_SECONDS = seconds
        from accounts.adapter import AccountAdapter

        message = AccountAdapter().validation_error("too_many_login_attempts").messages[0]
        assert said in message and "Forgot your password?" in message and "login" not in message


def test_a_phone_is_told_not_to_capitalise_or_correct_usernames(client):
    for path, field in (("/accounts/signup/", "id_username"), ("/accounts/login/", "id_login")):
        tag = re.search(rf'<input[^>]*id="{field}"[^>]*>', client.get(path).content.decode()).group(0)
        assert 'autocapitalize="none"' in tag and 'autocorrect="off"' in tag and 'spellcheck="false"' in tag
    tag = re.search(r'<input[^>]*id="id_display_name"[^>]*>', client.get("/accounts/signup/").content.decode()).group(0)
    assert "autocapitalize" not in tag  # a display name is ordinary writing


# --- U-07, U-20, U-34: pages that left people with nowhere to go ------------------------------------

def test_recovery_codes_say_what_they_are_for_and_the_download_says_whose_they_are():
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal import auth as totp

    browser = signed_in()
    from accounts.models import User

    user = User.objects.get(username="frodo")
    totp.TOTP.activate(user, totp.generate_totp_secret())
    codes = RecoveryCodes.activate(user).get_unused_codes()
    page = past_the_password(browser, "/accounts/2fa/recovery-codes/")
    assert "Save these now" in page and "only a Council admin can get you back in" in page and codes[0] in page
    text = past_the_password(browser, "/accounts/2fa/recovery-codes/download/")
    assert 'account "frodo"' in text and "http://testserver" in text and all(code in text for code in codes)


def test_the_code_step_of_signing_in_says_a_recovery_code_works_there():
    from allauth.mfa.totp.internal import auth as totp

    user = make_user()
    totp.TOTP.activate(user, totp.generate_totp_secret())
    browser = Browser()
    step = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    page = browser.get(step["Location"]).content.decode()
    assert "Lost your phone? Enter one of your recovery codes in the same box." in page
    assert 'form="logout-from-stage"' in page and 'id="logout-from-stage"' in page  # Cancel still has its form


def test_a_password_reset_ends_with_a_way_to_sign_in(client):
    page = client.get("/accounts/password/reset/key/done/").content.decode()
    assert "Password Changed" in page and re.search(r'<a class="button prominent" href="/accounts/login/">Sign In</a>', page)


def test_pc_accounts_does_not_tell_someone_with_nothing_that_they_claimed_it_all(client):
    from links.models import Link

    user = make_user()
    client.force_login(user)
    assert "linked any old accounts yet" in client.get("/linked/").content.decode()
    Link.objects.create(user=user, system="gemp", external_id="12", external_name="Frodo", proof="password")
    page = client.get("/linked/").content.decode()
    assert "have all been claimed by you" in page and "linked any old accounts yet" not in page
