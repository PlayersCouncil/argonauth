"""Second fix round, user experience: the re-walks' new issues (audit/recheck/findings/U2.md,
M2.md) and what they marked "Partly"."""
import re

import pytest
from django.conf import settings
from django.core import mail
from django.test import Client as Browser
from django.test import override_settings

from .helpers import PASSWORD, make_user
from .test_pages import signed_in_browser

pytestmark = pytest.mark.django_db

KEEP_THE_KEY = {"activate_totp": "accounts.totp_forms.ActivateTOTPForm"}


def main(body):
    return body.split("<main", 1)[1].split("</main>", 1)[0]


def text(body):
    """What a person reads: tags gone, spaces squeezed."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


def social_only(username="sam"):
    user = make_user(username)
    user.set_unusable_password()
    user.save()
    browser = Browser()
    browser.force_login(user)
    return user, browser


def current_code(secret):
    from allauth.mfa.totp.internal import auth as totp

    return totp.format_hotp_value(totp.hotp_value(secret, next(totp.yield_hotp_counters_from_time())))


# --- U2-05: "Confirm It's You" by emailed code, for an account with no password -----------

def ask_for_a_code(browser, next_url="/accounts/password/set/"):
    response = browser.post(f"/accounts/reauthenticate/code/?next={next_url}", {"recipient": "sam@example.com"})
    assert response.status_code == 302
    return response["Location"]


def test_the_code_page_is_in_the_account_pages_and_says_what_the_code_is_for():
    _, browser = social_only()
    page = browser.get(ask_for_a_code(browser))
    body = page.content.decode()
    words = text(main(body))
    assert '<nav class="side"' in body  # the account's own pages, not the entrance
    assert "Confirm It's You" in words and "Code From The Email" in words
    assert "We've emailed a code to sam@example.com" in words
    for stock in ("Enter Sign-In Code", "expires shortly", "sign-in code", "Request new code"):
        assert stock not in words
    # No notice repeating what the page says
    assert "has been sent" not in text(body)


def test_the_code_box_is_for_letters_typed_as_they_come():
    _, browser = social_only()
    box = re.search(r"<input[^>]*name=\"code\"[^>]*>", browser.get(ask_for_a_code(browser)).content.decode()).group(0)
    assert 'autocomplete="one-time-code"' in box and 'autocorrect="off"' in box and 'spellcheck="false"' in box


def test_the_code_email_says_what_it_is_for_and_what_to_do_if_that_was_not_you():
    _, browser = social_only()
    ask_for_a_code(browser)
    message = mail.outbox[-1]
    assert message.subject == "[PC Account] Your Code To Confirm It's You"
    body = message.body
    assert "sign-in code" not in body.lower()
    assert "PC account (sam)" in body
    assert "If this wasn't you" in body and settings.CONTACT_EMAIL in body
    assert "/accounts/sessions/" in body
    code = re.search(r"^ +(\S+)$", body, re.M).group(1)
    assert len(code) >= 8


def test_the_emailed_code_carries_on_to_where_the_person_was_going():
    _, browser = social_only()
    confirm = ask_for_a_code(browser)
    code = re.search(r"^ +(\S+)$", mail.outbox[-1].body, re.M).group(1)
    response = browser.post(confirm, {"code": code})
    assert response.status_code == 302 and response["Location"] == "/accounts/password/set/"


def test_a_wrong_code_is_said_beside_the_box():
    _, browser = social_only()
    confirm = ask_for_a_code(browser)
    body = browser.post(confirm, {"code": "WRONG-CODE"}).content.decode()
    assert 'id="id_code_error"' in body and 'aria-describedby="id_code_error"' in body


# --- S-18 / M2-03: one authenticator key per session -------------------------------------

def past_the_password(browser, path):
    response = browser.get(path)
    if response.status_code == 302 and "/reauthenticate/" in response["Location"]:
        assert browser.post(response["Location"], {"password": PASSWORD})["Location"] == path
        response = browser.get(path)
    assert response.status_code == 200, response.get("Location")
    return response.content.decode()


def activate_page(browser):
    body = past_the_password(browser, "/accounts/2fa/totp/activate/")
    return body, re.search(r'id="authenticator_secret"[^>]*>\s*([A-Z2-7]+)\s*<', body).group(1)


@override_settings(MFA_FORMS=KEEP_THE_KEY)
def test_the_authenticator_key_is_the_same_however_often_the_page_is_loaded():
    browser = signed_in_browser()
    _, first = activate_page(browser)
    _, again = activate_page(browser)
    assert first == again


@override_settings(MFA_FORMS=KEEP_THE_KEY)
def test_a_code_from_the_key_shown_before_a_reload_activates_it():
    from allauth.mfa.models import Authenticator

    browser = signed_in_browser()
    _, secret = activate_page(browser)
    activate_page(browser)  # the tab was reloaded while the person was in the app
    response = browser.post("/accounts/2fa/totp/activate/", {"code": current_code(secret)})
    assert response.status_code == 302
    assert Authenticator.objects.filter(type=Authenticator.Type.TOTP).count() == 1
    # Once activated, setting up again (after switching it off) starts with a new key
    Authenticator.objects.all().delete()
    _, fresh = activate_page(browser)
    assert fresh != secret


@override_settings(MFA_FORMS=KEEP_THE_KEY)
def test_a_new_session_gets_a_new_key():
    user = make_user()
    _, first = activate_page(signed_in_browser(user))
    _, second = activate_page(signed_in_browser(user))
    assert first != second


def test_the_qr_image_describes_itself_and_does_not_read_out_the_key():
    body, secret = activate_page(signed_in_browser())
    alt = re.search(r'<img[^>]*class="qr"[^>]*>', body).group(0)
    assert secret not in alt and 'alt="QR code for your authenticator app"' in alt


def test_the_activate_page_labels_the_code_box_in_title_case_and_brings_up_the_number_pad():
    body, _ = activate_page(signed_in_browser())
    assert '<label for="id_code">Code From The App</label>' in body
    assert "Authenticator code" not in body
    box = re.search(r'<input[^>]*name="code"[^>]*>', body).group(0)
    assert 'inputmode="numeric"' in box


@override_settings(MFA_FORMS=KEEP_THE_KEY)
def test_the_kept_key_form_still_brings_up_the_number_pad():
    body, _ = activate_page(signed_in_browser())
    assert 'inputmode="numeric"' in re.search(r'<input[^>]*name="code"[^>]*>', body).group(0)


def test_open_it_in_the_app_comes_before_the_qr_code():
    body, _ = activate_page(signed_in_browser())
    assert body.index('id="authenticator_link"') < body.index('class="qr"')


# --- Two-factor pages and emails in the account's words (U-39, M2-07) -------------------

def test_the_two_factor_page_says_sign_in():
    words = text(main(signed_in_browser().get("/accounts/2fa/").content.decode()))
    assert "whenever you sign in" in words and "log in" not in words


def turn_on_two_factor(user):
    from allauth.mfa.totp.internal import auth as totp
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes

    secret = totp.generate_totp_secret()
    totp.TOTP.activate(user, secret)
    RecoveryCodes.activate(user)
    return secret


def signed_in_with_two_factor():
    user = make_user()
    secret = turn_on_two_factor(user)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD})["Location"] == "/accounts/2fa/authenticate/"
    assert browser.post("/accounts/2fa/authenticate/", {"code": current_code(secret)}).status_code == 302
    return browser


def test_generating_new_recovery_codes_can_be_called_off():
    body = main(past_the_password(signed_in_with_two_factor(), "/accounts/2fa/recovery-codes/generate/"))
    words = text(body)
    assert "Are you sure?" not in words and "This action will invalidate" not in words
    assert re.search(r'<a href="/accounts/2fa/"[^>]*>\s*Cancel\s*</a>', body)
    assert "Generate New Codes" in words


def test_switching_off_the_authenticator_says_what_happens_and_can_be_called_off():
    body = main(past_the_password(signed_in_with_two_factor(), "/accounts/2fa/totp/deactivate/"))
    words = text(body)
    assert "authenticator app based authentication" not in words and "Are you sure?" not in words
    assert "recovery codes will stop working" in words
    assert re.search(r'<a href="/accounts/2fa/"[^>]*>\s*Cancel\s*</a>', body)


def test_confirm_its_you_with_the_authenticator_is_a_sentence():
    from allauth.mfa.totp.internal import auth as totp

    user = make_user()
    user.set_unusable_password()
    user.save()
    totp.TOTP.activate(user, totp.generate_totp_secret())
    browser = Browser()
    browser.force_login(user)
    words = text(main(browser.get("/accounts/2fa/reauthenticate/").content.decode()))
    assert "Enter an authenticator code:" not in words
    assert "six-digit code from your authenticator app" in words


@pytest.mark.parametrize("template, subject, sentence", [
    ("mfa/email/totp_activated", "Two-Factor Authentication Was Turned On", "Two-factor authentication was turned on"),
    ("mfa/email/totp_deactivated", "Two-Factor Authentication Was Turned Off", "Two-factor authentication was turned off"),
    ("mfa/email/recovery_codes_generated", "New Recovery Codes Were Generated", "New recovery codes were generated"),
])
def test_two_factor_emails_name_the_feature_the_same_way(template, subject, sentence):
    from allauth.account.adapter import get_adapter
    from allauth.core.context import request_context
    from django.test import RequestFactory

    user = make_user()
    request = RequestFactory().get("/", HTTP_USER_AGENT="Mozilla/5.0 (X11; Linux x86_64) Chrome/120.0")
    request.user = user
    with request_context(request):
        get_adapter().send_notification_mail(template, user)
    message = mail.outbox[-1]
    assert message.subject == "[PC Account] " + subject
    assert sentence in message.body and "PC account (frodo)" in message.body


# --- U2-18: the admin-action emails say where to write -----------------------------------

def test_admin_action_emails_give_the_contact_address():
    from accounts import two_factor

    user = make_user()
    turn_on_two_factor(user)
    two_factor.remove(user, "admin:root", "lost phone")
    two_factor.tell(user, "Your Password Was Changed By An Admin", "account/email/password_set_by_admin.txt")
    removed, password = mail.outbox[-2], mail.outbox[-1]
    assert removed.subject == "[PC Account] Two-Factor Authentication Was Removed From Your Account"
    assert "two-factor authentication" in removed.body and "sign-in" not in removed.subject.lower()
    for message in (removed, password):
        assert settings.CONTACT_EMAIL in message.body and "tell a Council admin" not in message.body


# --- U-34: PC Accounts does not say "all" ---------------------------------------------------

def test_pc_accounts_does_not_say_every_old_account_is_claimed(client):
    from links.models import Link

    user = make_user()
    client.force_login(user)
    Link.objects.create(user=user, system="gemp", external_id="12", external_name="Frodo", proof="password")
    words = text(main(client.get("/linked/").content.decode()))
    assert "These legacy PC accounts have been claimed by you." in words
    assert "all been claimed" not in words


# --- M2-07, M-17, U2-14: words that matched the desktop layout only; things to tap -----

def test_the_profile_names_the_button_for_a_new_username_rather_than_where_it_sits():
    words = text(main(signed_in_browser().get("/").content.decode()))
    assert "beside it" not in words and "ask an admin with Request Username Change" in words


def test_cancel_on_the_username_request_is_a_button_sized_link():
    body = main(signed_in_browser().get("/username/").content.decode())
    assert re.search(r'<a class="button secondary" href="/">Cancel</a>', body)


def test_the_header_and_footer_links_are_made_tall_enough_to_tap_on_a_touch_screen():
    from pathlib import Path

    css = (Path(settings.BASE_DIR) / "static" / "bars.css").read_text()
    touch = css.split("@media (pointer: coarse)", 1)[1]
    assert ".top a:not(.brand)" in touch and ".foot .bar a" in touch


# --- U2-08, U2-09: one way back, not two -----------------------------------------------

def test_the_two_factor_step_has_cancel_and_no_link_that_loops_back_to_it():
    user = make_user()
    turn_on_two_factor(user)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": user.username, "password": PASSWORD})["Location"] == "/accounts/2fa/authenticate/"
    body = main(browser.get("/accounts/2fa/authenticate/").content.decode())
    assert "Back To Sign In" not in body and 'form="logout-from-stage"' in body


def test_the_finished_reset_says_it_once_and_offers_one_way_on(client):
    make_user()
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+(/accounts/password/reset/key/\S+)", mail.outbox[-1].body).group(1)
    form_url = client.get(link)["Location"]
    new = "a quite new password 77"
    done = client.post(form_url, {"password1": new, "password2": new}, follow=True)
    body = main(done.content.decode())
    assert "Password Changed" in body and "successfully changed" not in body
    assert body.count('href="/accounts/login/"') == 1 and "way-back" not in body
    # ...and the notice is not left waiting for the next page either
    assert "successfully changed" not in client.get("/accounts/login/").content.decode()


def test_a_broken_sign_in_link_has_one_way_back(client):
    body = main(client.get("/identity/o/authorize?client_id=nobody&response_type=code").content.decode())
    assert body.count("Back To Sign In") == 1


# --- U-40, U-49: the mod queue's log in whole sentences; a note box with a label -------

def test_the_queue_log_is_whole_sentences_with_the_person_in_them():
    from modqueue.models import Item

    from .test_hardening import signed_in, staff_browser

    frodo = make_user("frodo")
    assert signed_in(frodo).post("/username/", {"username": "Strider", "reason": "Bree."}).status_code == 302
    item = Item.objects.get()
    browser = staff_browser()
    browser.post(f"/moderation/{item.pk}/", {"action": "note", "note": "Looking."})
    log = re.search(r'<ol class="queue-log">(.*?)</ol>', browser.get("/moderation/?status=all").content.decode(), re.S).group(1)
    assert re.search(r'<strong translate="no">frodo</strong> asked', log)
    assert re.search(r'<strong translate="no">\w+</strong> added a note', log)


def test_the_note_box_has_a_label_that_stays_in_sight():
    from modqueue.models import Item

    from .test_hardening import signed_in, staff_browser

    assert signed_in(make_user("frodo")).post("/username/", {"username": "Strider", "reason": "Bree."}).status_code == 302
    body = staff_browser().get("/moderation/").content.decode()
    item = Item.objects.get()
    assert f'<label class="queue-note-label" for="note-{item.pk}">Note (Optional)</label>' in body
    assert "placeholder=" not in re.search(r"<textarea[^>]*>", body).group(0)


# --- U-39, U-48, U2-19: plain and right words -------------------------------------------

def test_privacy_names_the_providers_offered_and_spells_redbook(client):
    words = text(main(client.get("/privacy/").content.decode()))
    assert "Facebook" not in words and "Discord or Google" in words
    assert "Redbook" not in words and "RedBook" in words


@pytest.mark.parametrize("template", ["socialaccount/login_cancelled.html", "socialaccount/authentication_error.html"])
def test_the_social_sign_in_dead_ends_say_sign_in(template, rf):
    from django.contrib.auth.models import AnonymousUser
    from django.template.loader import render_to_string

    request = rf.get("/")
    request.user = AnonymousUser()
    words = text(render_to_string(template, request=request))
    assert "log in" not in words.lower() and "login" not in words.lower() and "Sign-In" in words


def test_an_apps_sign_out_page_says_the_other_sites_in_a_plain_sentence():
    from django.template.loader import render_to_string

    words = text(render_to_string("idp/oidc/logout.html", {"asking_app": "GEMP"}))
    assert "The other sites you are signed in to keep you signed in until you sign out there too." in words


def test_the_account_already_exists_email_says_there_is_no_code(client):
    from .helpers import sign_up

    make_user()
    sign_up(client, username="frodo2", email="frodo@example.com")
    message = next(m for m in mail.outbox if "already" in m.body)
    assert "there isn't one" in message.body


# --- U-18: password managers can tell whose new password it is -------------------------

def username_box(body):
    return re.search(r'<input type="text" autocomplete="username"[^>]*>', body)


def test_change_and_set_password_carry_the_username_for_password_managers():
    box = username_box(signed_in_browser().get("/accounts/password/change/").content.decode())
    assert box and 'value="frodo"' in box.group(0) and "name=" not in box.group(0)
    _, browser = social_only()
    confirm = ask_for_a_code(browser)
    browser.post(confirm, {"code": re.search(r"^ +(\S+)$", mail.outbox[-1].body, re.M).group(1)})
    box = username_box(browser.get("/accounts/password/set/").content.decode())
    assert box and 'value="sam"' in box.group(0)


def test_the_reset_form_carries_the_username_for_password_managers(client):
    make_user()
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+(/accounts/password/reset/key/\S+)", mail.outbox[-1].body).group(1)
    box = username_box(client.get(client.get(link)["Location"]).content.decode())
    assert box and 'value="frodo"' in box.group(0)


def test_signing_out_the_other_browsers_says_it_in_the_buttons_words():
    from django.template.loader import render_to_string

    assert render_to_string("usersessions/messages/sessions_logged_out.txt").strip() == "Every other browser has been signed out."


def test_connected_logins_offers_providers_as_ordinary_buttons():
    from pathlib import Path

    css = (Path(settings.BASE_DIR) / "static" / "argonauth.css").read_text()
    assert ".content .providers button { width: auto; }" in css
