"""Third pass, between pressing Register and a confirmed address (Q-05 to Q-08, Q-10, Q-11,
U2-10 to U2-13, U2-20, U3-02 to U3-14, M-06, M2-05, M3-01 to M3-09). Through HTTP, as a
person (or a stranger) would."""
import re
import time
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import mail
from django.test import Client as Browser

from allauth.account.models import EmailAddress, EmailConfirmationHMAC

from accounts import emails, verification
from accounts.models import User

from .helpers import PASSWORD, authorize, dummy_login, make_client, make_user, sign_up

pytestmark = pytest.mark.django_db
PAGE = "/accounts/confirm-email/"
AGAIN = "/accounts/confirm-email/send-again/"
ENTER = "/accounts/confirm-email/code/"
STATUS = "/accounts/confirm-email/status/"


def later(seconds):
    return mock.patch("time.time", return_value=time.time() + seconds)


def code_in(message):
    found = re.search(r"^\s{4}(\d{6})$", message.body, re.M)
    return found.group(1) if found else None


def link_in(message):
    return re.search(r"https?://\S+/accounts/confirm-email/\S+", message.body).group(0)


def path_of(url):
    parts = urlsplit(url)
    return parts.path + (f"?{parts.query}" if parts.query else "")


def password_form_action(page):
    """Where the confirmation page's password form posts to, as a browser reads it."""
    import html

    for form in re.findall(r"<form\b[^>]*>.*?</form>", page.content.decode(), re.S):
        if 'name="password"' in form:
            action = re.search(r'action="([^"]*)"', form)
            return html.unescape(action.group(1)) if action and action.group(1) else page.request["PATH_INFO"]
    raise AssertionError("no password form on the page")


def into_app(browser=None, **person):
    """A browser sent here by an app, registering. Returns (browser, the app's request)."""
    browser = browser or Browser()
    to_sign_in, _ = authorize(browser)
    request = parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]
    assert sign_up(browser, next=request, **person)["Location"] == PAGE
    return browser, request


def main(html):
    return html[html.find("<main"):html.find("</main>")]


def normalised(html, *swaps):
    html = re.sub(r'name="csrfmiddlewaretoken" value="[^"]+"', "CSRF", html)
    html = re.sub(r'nonce="[^"]+"', "NONCE", html)
    html = re.sub(r'data-countdown="\d+"', 'data-countdown="N"', html)
    for old, new in swaps:
        html = html.replace(old, new)
    return html


# --- Q-05: Send Again answers the same whether or not the address has an owner -------------------

@pytest.mark.parametrize("app", [False, True], ids=["plain", "from-an-app"])
def test_send_again_says_one_thing_and_the_same_thing_for_a_registered_and_a_new_address(app):
    make_client()
    make_user("owner")
    pages, codes_shown = [], []
    for username, email in (("Prober1", "owner@example.com"), ("Prober2", "fresh@example.com")):
        browser = Browser()
        if app:
            into_app(browser, username=username, email=email)
        else:
            sign_up(browser, username=username, email=email)
        with later(verification.settings.RESEND_SECONDS + 5):
            page = browser.post(AGAIN, follow=True).content.decode()
        assert page.count("sent again to") == 1 and "Confirmation email sent" not in page
        codes_shown.append("verification-code-form" in page)
        pages.append(normalised(page, (email, "EMAIL"), (username, "USER")))
    assert pages[0] == pages[1]
    assert codes_shown == [app, app]


# --- Q-06: the read-only social email box ------------------------------------------------------

def test_social_sign_up_with_a_read_only_address_answers_the_same_for_a_registered_one():
    make_user("owner")
    pages = []
    for n, email in enumerate(("owner@example.com", "nobody@example.com")):
        browser = Browser()
        form = dummy_login(browser, 700 + n, email, verified=False)
        # What a browser sends: the read-only (disabled) box is not sent at all
        page = browser.post(form["Location"], {"username": f"Social{n}", "display_name": "S"}, follow=True).content.decode()
        assert email in page and "Send Again" in page
        pages.append(normalised(page, (email, "EMAIL"), (f"Social{n}", "USER")))
    assert pages[0] == pages[1]


# --- Q-07: confirming from another browser ---------------------------------------------------------

def test_the_link_elsewhere_leads_with_the_way_back_and_names_the_code_when_the_email_had_one():
    make_client()
    into_app(username="Phoner", email="phoner@example.org")
    message = mail.outbox[-1]
    assert "from any device" not in message.body
    assert "Or open this link instead. In any other browser it asks for your password first:" in message.body
    page = Browser().get(path_of(link_in(message))).content.decode()
    assert "Registered from <span translate=\"no\">Gemp</span>?" in page and "type the code from this email there" in page
    assert page.index("The easiest way") < page.index('type="password"')
    # Registered here directly: no code, so the way back is the link in that browser
    sign_up(Browser(), username="Directly", email="direct@example.org")
    page = Browser().get(path_of(link_in(mail.outbox[-1]))).content.decode()
    assert "open this link in that browser" in page and "type the code" not in page


def test_the_right_password_elsewhere_confirms_signs_in_there_and_names_the_app():
    make_client()
    waiting, request = into_app(username="Phoner", email="phoner@example.org")
    link = path_of(link_in(mail.outbox[-1]))
    phone = Browser()
    assert phone.get(STATUS).json() == {"state": "none"}
    assert waiting.get(STATUS).json() == {"state": "waiting"}
    # Posted where the page's own form posts, as a browser does (posting to the link itself
    # carried its ?app= along, which the form once did not: W-22)
    done = phone.post(password_form_action(phone.get(link)), {"password": PASSWORD})
    owner = User.objects.get(username="Phoner")
    assert EmailAddress.objects.get(user=owner).verified and phone.session["_auth_user_id"] == str(owner.pk)
    assert done["Location"] == link  # the link's own page, which now says what happened
    page = main(phone.get(link).content.decode())
    assert "is confirmed" in page and "Go back to <strong translate=\"no\">Gemp</strong>" in page
    assert "already been used" not in page and "You have confirmed" not in page
    # The browser that registered: told by its script, and carries on into the app, signed in
    assert waiting.get(STATUS).json() == {"state": "confirmed"}
    moved = waiting.get(PAGE)
    assert moved["Location"] == request and waiting.session["_auth_user_id"] == str(owner.pk)


def test_the_right_password_elsewhere_with_no_app_lands_on_the_account():
    sign_up(Browser(), username="Directly", email="direct@example.org")
    phone = Browser()
    done = phone.post(path_of(link_in(mail.outbox[-1])), {"password": PASSWORD})
    assert done["Location"] == "/" and "_auth_user_id" in phone.session


def test_the_right_password_elsewhere_still_asks_for_the_second_step():
    from allauth.mfa.totp.internal import auth as totp

    frodo = make_user("frodo")
    totp.TOTP.activate(frodo, totp.generate_totp_secret())
    added = EmailAddress.objects.create(user=frodo, email="second@example.org", verified=False, primary=False)
    link = f"/accounts/confirm-email/{EmailConfirmationHMAC.create(added).key}/"
    phone = Browser()
    done = phone.post(link, {"password": PASSWORD})
    assert done["Location"] == "/accounts/2fa/authenticate/"
    assert "_auth_user_id" not in phone.session  # not signed in until the second step


def test_a_wrong_password_is_the_boxs_own_error_after_a_redirect_with_the_username_for_password_managers():
    sign_up(Browser(), username="W" * 21 + "_71c98ee8", email="long@example.org")
    link = path_of(link_in(mail.outbox[-1]))
    phone = Browser()
    answer = phone.post(link, {"password": "not the password at all"})
    assert answer.status_code == 302 and answer["Location"] == link  # Back never resends a form
    page = main(phone.get(link).content.decode())
    assert re.search(r'<div class="field has-error">\s*<label for="id_password">', page)
    assert "That isn&#x27;t the password for this account." in page
    assert 'aria-invalid="true"' in page
    assert re.search(r'<input type="text" autocomplete="username" value="W{21}_71c98ee8" hidden', page)
    # A new sign-up's password cannot be reset until its address is confirmed: not offered (M4-03)
    assert 'href="/accounts/password/reset/"' not in page and "Don't know the password?" in page
    # Said once: the next look at the page is clean
    assert "isn&#x27;t the password" not in phone.get(link).content.decode()
    assert not EmailAddress.objects.get(email="long@example.org").verified


def test_sign_in_first_is_offered_only_to_an_account_that_can_sign_in():
    sign_up(Browser(), username="NewOne", email="new@example.org")
    page = Browser().get(path_of(link_in(mail.outbox[-1]))).content.decode()
    assert "Or sign in to that account first" not in page  # it cannot until this is confirmed
    frodo = make_user("frodo")
    added = EmailAddress.objects.create(user=frodo, email="second@example.org", verified=False, primary=False)
    link = f"/accounts/confirm-email/{EmailConfirmationHMAC.create(added).key}/"
    page = Browser().get(link).content.decode()
    assert f'href="/accounts/login/?next={link.replace("/", "%2F").replace(":", "%3A")}">Or sign in to that account first' in page


def test_an_account_made_with_a_provider_signs_in_with_it_and_comes_back_to_one_press_of_confirm():
    laptop = Browser()
    form = dummy_login(laptop, 811, "quiet@example.org", verified=False)
    laptop.post(form["Location"], {"username": "Quiet", "display_name": "Q"})
    owner = User.objects.get(username="Quiet")
    assert not owner.has_usable_password()
    link = path_of(link_in(mail.outbox[-1]))
    phone = Browser()
    page = phone.get(link).content.decode()
    assert "Sign In With Dummy" in page and 'name="password"' not in page
    assert re.search(r'formaction="/accounts/dummy/login/\?process=login&amp;next=%2Faccounts%2Fconfirm-email%2F', page)
    # The provider sign-in, carrying the link, comes back to it...
    back = dummy_login(phone, 811, "quiet@example.org", verified=False, next_url=link)
    assert phone.get(back["Location"])["Location"] == link
    page = phone.get(link).content.decode()
    assert 'name="password"' not in page and "Sign In With Dummy" not in page
    # ...where Confirm is one press, and the end says so: not "already used"
    end = phone.post(link, follow=True).content.decode()
    assert EmailAddress.objects.get(user=owner).verified and phone.session["_auth_user_id"] == str(owner.pk)
    assert "is confirmed" in main(end) and "already been used" not in end


def test_the_apps_name_on_a_link_is_only_what_this_site_signed():
    make_client()
    make_client("redbook", system="")
    into_app(username="Phoner", email="phoner@example.org")
    link = path_of(link_in(mail.outbox[-1]))
    page = Browser().get(link.replace("?app=", "?app=x")).content.decode()
    assert "Registered from" not in page
    other = EmailAddress.objects.create(user=make_user("sam"), email="sam2@example.org", verified=False)
    note = verification.sign_link_app(other.pk, "redbook", True)
    assert "Registered from" not in Browser().get(f"{link.split('?')[0]}?app={note}").content.decode()


def test_a_link_for_an_address_another_account_has_confirmed_says_so_usefully():
    sign_up(Browser(), username="Mallory", email="frodo@example.com")
    link = path_of(link_in(mail.outbox[-1]))
    make_user("frodo")
    page = main(Browser().get(link).content.decode())
    assert "This link was to add <strong>frodo@example.com</strong> to the PC account <strong>Mallory</strong>" in page
    assert "If that one is yours, nothing has changed" in page and "cannot be confirmed here" not in page


def test_the_confirmation_page_does_not_mail_the_password_when_it_fails(settings):
    settings.ADMINS = [("Admins", "admins@example.com")]
    settings.DEBUG = False
    sign_up(Browser(), username="Laptop", email="me@example.org", password1="registrants own 31 pw", password2="registrants own 31 pw")
    link = path_of(link_in(mail.outbox[-1]))
    with mock.patch("allauth.account.internal.flows.email_verification.verify_email_and_resume", side_effect=RuntimeError("db")):
        assert Browser(raise_request_exception=False).post(link, {"password": "registrants own 31 pw"}).status_code == 500
    errors = [m for m in mail.outbox if "admins@example.com" in m.to]
    assert errors and "registrants own 31 pw" not in errors[-1].body


# --- Q-08: a sign-up dropped by the cap of two, and mail held by the minute ------------------------

def three_sign_ups(email):
    first = Browser()
    sign_up(first, username="FirstOne", email=email)
    found = re.search(r"https?://\S+/accounts/confirm-email/\S+", mail.outbox[-1].body) if mail.outbox else None
    link = path_of(found.group(0)) if found else None
    for n in range(2):
        with later(100 * (n + 1)):
            sign_up(Browser(), username=f"Later{n}", email=email)
    return first, link


def test_a_dropped_sign_up_is_told_it_was_replaced_everywhere_and_nothing_claims_a_mail():
    first, link = three_sign_ups("shared@example.org")
    assert not User.objects.filter(username="FirstOne").exists()
    page = main(first.get(PAGE).content.decode())
    assert "This sign-up was replaced by a newer one" in page and 'href="/accounts/signup/">Register Again' in page
    assert "We have sent" not in page and "Send Again" not in page and "verification-code-form" not in page
    assert first.get(STATUS).json() == {"state": "replaced"}
    sent = len(mail.outbox)
    with later(1000):
        again = first.post(AGAIN, follow=True).content.decode()
    assert len(mail.outbox) == sent and "sent again" not in again
    dead = main(Browser().get(link).content.decode())
    assert "replaced by a newer one" in dead and "sign in and you will be sent a new link" not in dead


def test_a_dropped_sign_up_from_an_app_offers_register_again_into_the_app_and_its_code_counts_nothing():
    make_client()
    first, request = into_app(username="FirstOne", email="shared@example.org")
    code = code_in(mail.outbox[-1])
    for n in range(2):
        with later(100 * (n + 1)):
            into_app(username=f"Later{n}", email="shared@example.org")
    first.post(ENTER, {"code": code})
    from argonauth import ratelimit

    assert ratelimit.used(verification.WRONG_CODES, "shared@example.org") == 0
    page = first.get(PAGE).content.decode()
    assert re.search(r'href="/accounts/signup/\?next=%2Fidentity%2Fo%2Fauthorize[^"]*">Register Again', page)


def test_a_registered_address_is_replaced_the_same_way_as_a_new_one():
    make_user("owner")
    taken, _ = three_sign_ups("owner@example.com")
    fresh, _ = three_sign_ups("fresh@example.org")
    pages = [normalised(main(b.get(PAGE).content.decode()), (e, "EMAIL")) for b, e in ((taken, "owner@example.com"), (fresh, "fresh@example.org"))]
    assert "replaced by a newer one" in pages[0] and pages[0] == pages[1]


def test_a_second_sign_up_inside_the_minute_is_told_its_mail_has_not_gone_yet_whatever_the_address():
    make_user("owner")
    pages = []
    for email in ("owner@example.com", "fresh@example.org"):
        sign_up(Browser(), username="Earlier" + email[0], email=email)
        browser = Browser()
        sent = len(mail.outbox)
        sign_up(browser, username="Second" + email[0], email=email)
        assert len(mail.outbox) == sent  # none went: one went to that address moments ago
        page = main(browser.get(PAGE).content.decode())
        assert "No email has gone to" in page and "We have sent" not in page
        pages.append(normalised(page, (email, "EMAIL")))
        # Once the minute is out, Send Again sends this sign-up's
        with later(verification.settings.RESEND_SECONDS + 5):
            assert "sent again to" in browser.post(AGAIN, follow=True).content.decode()
        assert len(mail.outbox) == sent + 1
    assert pages[0] == pages[1]


def test_ten_sign_ups_one_after_another_leave_two_and_a_drop_never_takes_a_newer_one():
    for n in range(10):
        sign_up(Browser(), username=f"pile{n}", email="pile@example.org")
    assert sorted(User.objects.filter(emailaddress__email="pile@example.org").values_list("username", flat=True)) == ["pile8", "pile9"]
    # The run for an older sign-up that finishes last leaves the newer ones alone
    assert emails.drop_older_waiting_sign_ups("pile@example.org", keep=User.objects.get(username="pile8")) == 0
    assert User.objects.filter(emailaddress__email="pile@example.org").count() == 2


# --- Q-10: a mail held back by the day's allowance --------------------------------------------------

@pytest.fixture
def no_mail_allowance(settings):
    settings.MAIL_CAUSED_PER_ADDRESS = (0, 24 * 60 * 60)


def test_a_held_back_mail_is_never_said_to_be_sent_on_sign_up_send_again_or_reset(no_mail_allowance):
    make_user("owner")
    pages = []
    for username, email in (("Held1", "owner@example.com"), ("Held2", "fresh@example.org")):
        browser = Browser()
        page = browser.post("/accounts/signup/", {
            "username": username, "email": email, "display_name": "H", "password1": PASSWORD, "password2": PASSWORD,
        }, follow=True).content.decode()
        for text in (page, browser.get(PAGE).content.decode()):
            assert "No email was sent: too many have been asked for from your network today." in text
            assert "We have sent" not in text and "Confirmation email sent" not in text
            assert "verification-code-form" not in text
        with later(verification.settings.RESEND_SECONDS + 5):
            again = browser.post(AGAIN, follow=True).content.decode()
        assert "sent again" not in again and again.count("No email was sent") == 1
        pages.append(normalised(main(again), (email, "EMAIL")))
    assert pages[0] == pages[1]
    assert not mail.outbox
    reset = Browser().post("/accounts/password/reset/", {"email": "owner@example.com"}, follow=True).content.decode()
    assert "No email was sent" in reset and "We&#x27;ve sent you an email" not in reset


# --- Q-11: a decoy's wrong codes do not spend the address's ----------------------------------------

def test_wrong_codes_at_a_decoy_spend_nothing_of_the_address_and_the_decoy_still_runs_out():
    make_client()
    start = time.time()
    for i in range(4):
        with mock.patch("time.time", return_value=start + i * 70):
            bot, _ = into_app(username=f"Bot{i}x", email="victim@example.org", website="http://spam")
            for _ in range(5):
                bot.post(ENTER, {"code": "000000"})
    assert not mail.outbox and not EmailAddress.objects.exists()
    # The decoys, from that network, are now told the day's codes are spent, as a real box would be
    assert "Too many wrong codes today" in bot.get(PAGE).content.decode()
    with mock.patch("time.time", return_value=start + 400):
        into_app(username="RealVictim", email="victim@example.org")
    assert code_in(mail.outbox[-1]) is not None


# --- U2-10, M2-05, U3-13: a wrong emailed code -------------------------------------------------------

def test_a_wrong_code_is_the_boxs_own_error_and_the_box_stays():
    make_client()
    browser, _ = into_app()
    page = browser.post(ENTER, {"code": "000000" if code_in(mail.outbox[-1]) != "000000" else "111111"}, follow=True).content.decode()
    body = main(page)
    assert re.search(r'<div class="field has-error">\s*<label for="id_verification_code">', body)
    assert 'aria-describedby="id_verification_code_error id_verification_code_helptext" aria-invalid="true"' in body
    assert page.count("isn&#x27;t the code") == 1 and '<ul class="messages"' not in page


def test_the_first_emails_code_after_send_again_is_said_to_be_replaced():
    make_client()
    browser, _ = into_app()
    first = code_in(mail.outbox[-1])
    with later(verification.settings.RESEND_SECONDS + 5):
        browser.post(AGAIN)
        assert code_in(mail.outbox[-1]) != first
        page = browser.post(ENTER, {"code": first}, follow=True).content.decode()
    assert "That code was replaced by a newer email." in page


def test_the_days_last_wrong_code_is_said_once():
    make_client()
    browser, _ = into_app()
    start = time.time()
    for round_ in range(4):
        with mock.patch("time.time", return_value=start + round_ * (verification.settings.RESEND_SECONDS + 5)):
            if round_:
                browser.post(AGAIN)
            for _ in range(5):
                page = browser.post(ENTER, {"code": "000000"}, follow=True).content.decode()
    assert page.count("Too many wrong codes") == 1 and "verification-code-form" not in page


# --- M-06: the waiting page moves on by itself ------------------------------------------------------

def test_the_waiting_page_carries_the_address_to_ask_about_and_the_script_has_no_inline_part():
    browser = Browser()
    sign_up(browser)
    page = browser.get(PAGE).content.decode()
    assert 'data-waiting-status="/accounts/confirm-email/status/"' in page
    assert browser.get(STATUS)["Cache-Control"].startswith("max-age=0")
    assert "<script>" not in page
