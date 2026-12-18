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


def test_confirming_anywhere_else_verifies_signs_in_there_and_moves_the_waiting_tab_on():
    # (Was "...signs nobody in": Q-07 has the right password sign that browser in, and the
    # tab that registered carry on by itself into the app.)
    from urllib.parse import urlsplit

    browser, request, link = register_on_the_way_into_an_app()
    phone = Browser()
    done = phone.post(link, {"password": PASSWORD})  # not the browser that registered: the password is asked
    assert done["Location"].startswith(urlsplit(link).path) and "_auth_user_id" in phone.session
    assert "Go back to <strong translate=\"no\">Gemp</strong>" in phone.get(done["Location"]).content.decode()
    # The tab that registered stops waiting, and carries on to the app, signed in
    moved = browser.get("/accounts/confirm-email/")
    assert moved.status_code == 302 and moved["Location"] == request and "_auth_user_id" in browser.session
    assert not mail.outbox[1:]  # nothing further was mailed


def test_the_waiting_page_offers_the_way_on_for_someone_who_used_another_device():
    browser, request, _ = register_on_the_way_into_an_app()
    page = browser.get("/accounts/confirm-email/").content.decode()
    assert re.search(r'Opened the link on another device\?\s*<a href="/accounts/confirm-email/">Carry on here</a>', page)


# --- X-05: a form from a page that has gone out of date ---------------------------------------------

def strict():
    return Browser(enforce_csrf_checks=True)


def test_a_stale_form_gets_the_sites_own_page_with_a_way_back():
    page = strict().post("/accounts/signup/?next=/somewhere", {"username": "x"})
    html = page.content.decode()
    assert page.status_code == 403 and "That Page Was Out Of Date" in html and "Nothing was changed" in html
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
    sam.post(link)  # sam is not that account: without its password the button does nothing
    assert not EmailAddress.objects.get(email="frodo@example.com").verified and "_auth_user_id" in sam.session
    sam.post(link, {"password": PASSWORD})
    # Signed out as sam, and (the password was just proved: Q-07) signed in as the account confirmed
    frodo = EmailAddress.objects.get(email="frodo@example.com")
    assert frodo.verified and sam.session["_auth_user_id"] == str(frodo.user_id)


def test_ones_own_link_says_nothing_about_signing_out(client):
    from .helpers import sign_up, verification_link

    sign_up(client)
    page = client.get(verification_link()).content.decode()
    assert "Is <strong>frodo@example.com</strong> an email address of the PC account <strong>Frodo</strong>?" in page
    assert "signed in as" not in page and "will sign" not in page


def test_a_link_opened_a_second_time_says_what_to_do(client):
    from .helpers import sign_up, verification_link

    sign_up(client)
    link = verification_link()
    client.post(link)
    page = Browser().get(link).content.decode()
    # Says what became of it (M3-01): not "already used, or expired"
    assert "<strong>frodo@example.com</strong> is confirmed" in page and 'href="/accounts/login/"' in page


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
    assert "have been claimed by you" in page and "linked any old accounts yet" not in page


# --- U-06, U-37: which app, and what signing out covers ----------------------------------------------

def test_the_sign_in_and_register_pages_name_the_app_that_sent_the_person():
    from .helpers import authorize, make_client

    make_client()  # "gemp", named Gemp
    browser = Browser()
    to_sign_in, _ = authorize(browser)
    page = browser.get(to_sign_in["Location"]).content.decode()
    assert re.search(r'<p class="lede">Sign in to <strong translate="no">[^<]+</strong> with your PC account\.</p>', page)
    register = re.search(r'href="(/accounts/signup/\?next=[^"]+)"', page).group(1).replace("&amp;", "&")
    assert re.search(r'Register to carry on to <strong translate="no">[^<]+</strong>\.', browser.get(register).content.decode())
    # Arriving for no app, or with a `next` that only looks like one, says nothing of the kind
    for plain in ("/accounts/login/", "/accounts/login/?next=/accounts/email/", "/accounts/login/?next=https://evil.example/identity/o/authorize?client_id=gemp"):
        said = Browser().get(plain).content.decode()
        assert "carry on to" not in said and "with your PC account" not in said


def test_signing_in_on_the_way_to_an_app_leaves_no_notice_to_turn_up_later():
    from .helpers import authorize, make_client

    make_client()
    make_user()
    browser = Browser()
    to_sign_in, _ = authorize(browser)
    onward = browser.post(to_sign_in["Location"], {"login": "frodo", "password": PASSWORD})
    assert "/identity/o/authorize" in onward["Location"]
    browser.get(onward["Location"])
    assert "signed in as" not in browser.get("/").content.decode()
    # Signing in to the account's own pages still says so
    other = Browser()
    other.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert "signed in as" in other.get("/").content.decode()


def test_sign_out_says_what_it_does_not_cover_and_can_be_backed_out_of():
    browser = signed_in()
    page = browser.get("/accounts/logout/").content.decode()
    assert "keep you signed in until you sign out there too" in page
    assert re.search(r'<a href="/"\s+class="button secondary"\s*>\s*Stay Signed In', page)


def test_an_apps_sign_out_page_names_the_app():
    from oidc.clients import save_client

    _, secret = save_client(client_id="redbook", name="Red Book", redirect_uris=["https://rb.example/cb"], post_logout_uris=["https://rb.example/out"])
    browser = signed_in()
    # A client_id alone is a link anyone can write: the page does not claim the app did anything
    page = browser.get("/identity/o/logout", {"client_id": "redbook", "post_logout_redirect_uri": "https://rb.example/out"}).content.decode()
    assert "has signed you out" not in page and ">Stay Signed In<" in page.replace("\n", "").replace("  ", "")
    # Nor does an ID token Red Book was given to someone else (N3-T4-04): the page still asks,
    # and does not say Red Book signed this person out
    from .helpers import authorize, code_from, redeem

    other = Browser()
    other.force_login(make_user("sam"))
    response, verifier = authorize(other, client_id="redbook", scope="openid profile", redirect="https://rb.example/cb")
    hint = redeem(Browser(), code_from(response), verifier, client_id="redbook", secret=secret, redirect="https://rb.example/cb")
    assert hint.status_code == 200, hint.content
    page = browser.get("/identity/o/logout", {"id_token_hint": hint.json()["id_token"], "post_logout_redirect_uri": "https://rb.example/out"}).content.decode()
    assert "has signed you out" not in page and ">Stay Signed In<" in page.replace("\n", "").replace("  ", "")


# --- Smaller things -------------------------------------------------------------------------------------

def test_small_things_about_typing_on_a_phone(client):
    from allauth.mfa.totp.internal import auth as totp

    from .helpers import sign_up

    login = re.search(r'<input[^>]*id="id_login"[^>]*>', client.get("/accounts/login/").content.decode()).group(0)
    assert 'autocomplete="username"' in login
    sign_up(client)
    assert 'sent an email to <strong translate="no">frodo@example.com</strong>' in client.get("/accounts/confirm-email/").content.decode()
    user = make_user("sam")
    totp.TOTP.activate(user, totp.generate_totp_secret())
    browser = Browser()
    step = browser.post("/accounts/login/", {"login": "sam", "password": PASSWORD})
    code = re.search(r'<input[^>]*name="code"[^>]*>', browser.get(step["Location"]).content.decode()).group(0)
    assert 'inputmode="numeric"' in code and 'autocomplete="one-time-code"' in code


# --- Minor items --------------------------------------------------------------------------------------

def test_username_rules_are_under_the_box_before_any_mistake(client):
    page = client.get("/accounts/signup/").content.decode()
    hint = "3 to 30 letters, digits, underscores or hyphens. You sign in with this."
    assert re.search(r'<span class="help" id="id_username_helptext">' + re.escape(hint), page)
    assert 'aria-describedby="id_username_helptext"' in page
    short = client.post("/accounts/signup/", {"username": "ab", "email": "a@example.com", "display_name": "A", "password1": PASSWORD, "password2": PASSWORD}).content.decode()
    assert "Ensure this value" not in short and "3 to 30 letters" in short


def test_the_current_password_is_not_a_new_password():
    browser = signed_in()
    page = browser.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": PASSWORD, "password2": PASSWORD})
    assert page.status_code == 200 and "your current password" in page.content.decode() and not mail.outbox


def test_resend_verification_waits_out_its_minute_on_the_button(settings):
    from allauth.account.models import EmailAddress

    browser = signed_in()
    from accounts.models import User

    EmailAddress.objects.create(user=User.objects.get(username="frodo"), email="second@example.com", verified=False, primary=False)
    button = r'<button type="submit" name="action_send"[^>]*>'
    assert "data-countdown" not in re.search(button, browser.get("/accounts/email/").content.decode()).group(0)
    browser.post("/accounts/email/", {"email": "second@example.com", "action_send": ""})
    assert len(mail.outbox) == 1
    assert f'data-countdown="{settings.RESEND_SECONDS}"' in re.search(button, browser.get("/accounts/email/").content.decode()).group(0)


@pytest.mark.parametrize("agent, shown", [
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0", "Firefox on Windows"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15", "Safari on Mac"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
    ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", "Chrome on Android"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0", "Edge on Windows"),
    ("curl/8.5.0", "an unknown browser"),
    ("", "an unknown browser"),
])
def test_the_sessions_page_names_browsers_as_people_do(agent, shown):
    from accounts.templatetags.argonauth import browser as browser_name  # the one reading of it: accounts/useragent.py

    assert browser_name(agent) == shown


def test_the_sessions_page_with_one_session_offers_nothing_to_press():
    page = signed_in().get("/accounts/sessions/", HTTP_USER_AGENT="x").content.decode()
    assert "This Browser" in page and "This is the only one." in page and "Sign Out The Other Browsers" not in page


def test_the_connect_page_names_its_two_buttons_and_offers_the_forgotten_password_route():
    from .helpers import dummy_login

    make_user()
    browser = Browser()
    assert dummy_login(browser, 1, "frodo@example.com")["Location"] == "/accounts/connect-existing/"
    browser.post("/accounts/connect-existing/", {"action": "send_code"})
    page = browser.get("/accounts/connect-existing/").content.decode()
    assert "Connect With The Code" in page and "Connect With My Password" in page
    assert 'href="/accounts/password/reset/"' in page
    assert "works for 5 minutes" in mail.outbox[-1].body  # as long as the page it is typed into


def test_small_things_on_the_entrance_pages_and_privacy(client):
    # A way back to Sign In on entrance pages that have no way of their own; none on those
    # that do: the Sign In / Register tabs, or their own Sign In button (U2-09)
    assert re.search(r'<p class="way-back"><a href="/accounts/login/">Back To Sign In</a></p>', client.get("/accounts/confirm-email/").content.decode())
    for path in ("/accounts/login/", "/accounts/signup/", "/accounts/password/reset/", "/accounts/password/reset/key/done/"):
        assert "way-back" not in client.get(path).content.decode(), path
    # Privacy is the one page readable with JavaScript off, and its address can be pressed
    privacy = client.get("/privacy/").content.decode()
    from django.conf import settings

    # ...the site's own contact address, whatever it is set to (Decision 14: none is built in)
    assert settings.CONTACT_EMAIL == "accounts@localhost" and "lotrtcgpc" not in privacy
    assert "<noscript>" not in privacy and f'href="mailto:{settings.CONTACT_EMAIL}"' in privacy and "Back To Sign In" in privacy
    assert "<noscript>" in client.get("/accounts/login/").content.decode()
    client.force_login(make_user())
    assert "Back To Sign In" not in client.get("/privacy/").content.decode()
    assert "way-back" not in client.get("/accounts/reauthenticate/?next=/").content.decode()
