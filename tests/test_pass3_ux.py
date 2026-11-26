"""The third fix round's user-experience leftovers (U3 and M3 write-ups).

The behaviours that live in argonauth.js are tested in a real browser (Playwright with
Chrome, against Django's live server). Those tests are skipped where Playwright or Chrome
is not installed; everything else runs everywhere.
"""
import os
import re

import pytest

from tests.helpers import PASSWORD, make_user

DESKTOP = {"viewport": {"width": 1280, "height": 800}}
PHONE_320 = {"viewport": {"width": 320, "height": 568}, "has_touch": True, "is_mobile": True}
PHONE_390 = {"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True}


# --- A real browser --------------------------------------------------------------

@pytest.fixture(scope="module")
def chrome():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    # Playwright's own loop runs in this thread; Django's database calls in the test then
    # look as if they came from async code, which they do not
    os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Chrome cannot be started here: {e}")
        yield browser
        browser.close()


@pytest.fixture
def site(live_server, chrome):
    """Open pages of the live server in a fresh browser context of a given size."""
    contexts = []

    def open_page(path, device=DESKTOP, signed_in_as=None):
        context = chrome.new_context(**device)
        contexts.append(context)
        page = context.new_page()
        if signed_in_as:
            page.goto(live_server.url + "/accounts/login/")
            page.fill("#id_login", signed_in_as)
            page.fill("#id_password", PASSWORD)
            page.locator("main button[type=submit]").first.click()
            page.wait_for_load_state()
        page.goto(live_server.url + path)
        return page

    open_page.url = live_server.url
    yield open_page
    for context in contexts:
        context.close()


def press(page, selector, device):
    if device.get("has_touch"):
        page.tap(selector)
    else:
        page.click(selector)


# --- U3-06: Show leaves the cursor where it was ---------------------------------------

@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("device", [DESKTOP, PHONE_390], ids=["desktop", "phone"])
def test_show_and_hide_leave_the_cursor_where_it_was(site, device):
    page = site("/accounts/login/", device)
    press(page, "#id_password", device)
    page.keyboard.type("secret12")
    page.evaluate("document.getElementById('id_password').setSelectionRange(3, 3)")
    press(page, ".with-reveal button", device)
    page.wait_for_timeout(50)
    assert page.evaluate("document.getElementById('id_password').type") == "text"
    assert page.evaluate("document.activeElement.id") == "id_password"
    assert page.evaluate("document.getElementById('id_password').selectionStart") == 3
    page.keyboard.type("X")
    assert page.input_value("#id_password") == "secXret12"
    press(page, ".with-reveal button", device)  # Hide
    page.wait_for_timeout(50)
    page.keyboard.type("Y")
    assert page.input_value("#id_password") == "secXYret12"
    assert page.evaluate("document.getElementById('id_password').type") == "password"


# --- M3-03: an error on an account page stays in view ------------------------------------

def _in_view(page):
    return page.evaluate("""() => {
        const r = document.activeElement.getBoundingClientRect();
        return r.top >= 0 && r.bottom <= window.innerHeight;
    }""")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("device", [PHONE_320, PHONE_390, DESKTOP], ids=["320", "390", "1280"])
def test_the_wrong_box_on_an_account_page_keeps_the_cursor_and_stays_in_view(site, device):
    make_user("frodo")
    page = site("/accounts/email/", device, signed_in_as="frodo")
    # Arrived at from the section list, as a person would on a phone (where it is folded
    # behind its button first: pass 4, M2-02)
    toggle = page.locator(".side-toggle")
    if toggle.is_visible():
        toggle.click()
    page.locator(".side a[href='/accounts/password/change/']").click()
    page.wait_for_load_state()
    page.fill("#id_oldpassword", PASSWORD)
    page.fill("#id_password1", "a long enough passphrase 42")
    page.fill("#id_password2", "a long enough passphrase 43")
    page.locator("main form button[type=submit]").first.click()
    page.wait_for_load_state()
    page.wait_for_timeout(200)
    assert page.evaluate("document.activeElement.id") == "id_password2"
    assert _in_view(page)


# --- U-18: the sign-in page's first box has the cursor on a computer ------------------------

@pytest.mark.django_db(transaction=True)
def test_sign_in_starts_in_the_first_box_on_a_computer(site):
    page = site("/accounts/login/", DESKTOP)
    page.wait_for_timeout(100)
    assert page.evaluate("document.activeElement.id") == "id_login"
    page.keyboard.type("frodo")
    assert page.input_value("#id_login") == "frodo"


@pytest.mark.django_db(transaction=True)
def test_sign_in_does_not_open_the_keyboard_on_a_touch_screen(site):
    page = site("/accounts/login/", PHONE_390)
    page.wait_for_timeout(100)
    assert page.evaluate("document.activeElement === document.body")


@pytest.mark.django_db(transaction=True)
def test_after_a_wrong_password_the_message_has_the_cursor_not_the_first_box(site):
    make_user("frodo")
    page = site("/accounts/login/", DESKTOP)
    page.fill("#id_login", "frodo")
    page.fill("#id_password", "not the password")
    page.locator("main button[type=submit]").first.click()
    page.wait_for_load_state()
    page.wait_for_timeout(100)
    assert page.evaluate("document.activeElement.id") != "id_login"


# --- U2-09: one way back to Sign In, not two ---------------------------------------------

def _main(body):
    return body.split("<main", 1)[1].split("</main>", 1)[0]


@pytest.mark.django_db
def test_the_reset_sent_page_has_only_the_sign_in_tab_as_its_way_back(client):
    make_user("frodo")
    body = _main(client.post("/accounts/password/reset/", {"email": "frodo@example.com"}, follow=True).content.decode())
    assert body.count('href="/accounts/login/"') == 1 and "Back To Sign In" not in body


@pytest.mark.django_db
def test_the_reset_form_has_cancel_and_no_second_way_back(client):
    import re

    from django.core import mail

    make_user("frodo")
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+(/accounts/password/reset/key/\S+)", mail.outbox[-1].body).group(1)
    body = _main(client.get(client.get(link)["Location"]).content.decode())
    assert 'form="logout-from-stage"' in body and "Back To Sign In" not in body
    # A used link has no form and no Cancel: it keeps the way back
    used = _main(client.get("/accounts/password/reset/key/1-nonsense/").content.decode())
    assert "This Link Has Already Been Used Or Has Expired" in used and "Back To Sign In" in used


# --- Security notices: the right remedy for an account with no password ---------------

def _notice(user):
    from allauth.account.adapter import get_adapter
    from django.core import mail
    from django.test import RequestFactory

    from allauth.core import context

    request = RequestFactory().get("/accounts/email/", HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0) Firefox/130.0")
    request.user = user
    with context.request_context(request):
        get_adapter(request).send_notification_mail("account/email/email_deleted", user, {"deleted_email": "old@example.com"})
    return mail.outbox[-1].body


@pytest.mark.django_db
def test_a_notice_to_an_account_with_a_password_says_reset_it():
    body = _notice(make_user("frodo"))
    assert "If this wasn't you, reset your password straight away" in body
    assert "/accounts/password/reset/" in body


@pytest.mark.django_db
def test_a_notice_to_an_account_with_no_password_says_set_one_and_names_its_login():
    from allauth.socialaccount.models import SocialAccount

    sam = make_user("sam")
    sam.set_unusable_password()
    sam.save()
    SocialAccount.objects.create(user=sam, provider="dummy", uid="1")
    body = _notice(sam)
    assert "reset your password" not in body
    assert "You sign in with Dummy. If this wasn't you, set a password for your PC account straight away" in body
    assert "/accounts/password/reset/" in body


@pytest.mark.django_db
def test_the_link_in_that_notice_does_set_a_first_password(client):
    from allauth.socialaccount.models import SocialAccount
    from django.core import mail

    sam = make_user("sam")
    sam.set_unusable_password()
    sam.save()
    SocialAccount.objects.create(user=sam, provider="dummy", uid="1")
    mail.outbox.clear()
    client.post("/accounts/password/reset/", {"email": "sam@example.com"})
    assert len(mail.outbox) == 1 and "/accounts/password/reset/key/" in mail.outbox[0].body


# --- U-39: allauth's leftover sentences, in the site's words ---------------------------

def _just_signed_in(client, user, method="password"):
    """As if the person had just signed in, so that no "Confirm It's You" step comes first."""
    import time

    from allauth.account.internal.flows import login

    session = client.session
    session[login._AUTHENTICATION_METHODS_USER_SESSION_KEY] = str(user.pk)
    session[login.AUTHENTICATION_METHODS_SESSION_KEY] = [{"method": method, "at": time.time(), "reauthenticated": True}]
    session.save()


@pytest.mark.django_db
def test_signing_in_says_so_with_the_name_the_header_shows(client):
    make_user("frodo", display_name="Frodo Baggins")
    client.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    page = client.get("/").content.decode()
    assert "signed in as Frodo Baggins." in page and "Successfully" not in page


@pytest.mark.django_db
def test_changing_and_setting_a_password_say_what_happened(client):
    user = make_user("frodo")
    client.force_login(user)
    new = "a quite new password 77"
    page = client.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}, follow=True).content.decode()
    assert "Your password has been changed." in page and "successfully" not in page
    user.set_unusable_password()
    user.save()
    from allauth.socialaccount.models import SocialAccount

    SocialAccount.objects.create(user=user, provider="dummy", uid="1")
    client.force_login(user)
    _just_signed_in(client, user, "code")
    page = client.post("/accounts/password/set/", {"password1": new, "password2": new}, follow=True).content.decode()
    assert "Your password is set. You can now sign in with your username or email address and this password." in page


@pytest.mark.django_db
def test_the_reset_page_says_signed_in_not_logged_in(client):
    client.force_login(make_user("frodo"))
    page = client.get("/accounts/password/reset/").content.decode()
    assert "already signed in as Frodo Baggins" in page and "logged in" not in page


@pytest.mark.django_db
def test_the_recovery_codes_count_is_plain_words(client):
    from tests.test_recheck_ux import turn_on_two_factor

    user = make_user("frodo")
    turn_on_two_factor(user)
    client.force_login(user)
    _just_signed_in(client, user)
    for path in ("/accounts/2fa/", "/accounts/2fa/recovery-codes/"):
        page = client.get(path).content.decode()
        assert "10 of your 10 recovery codes are still unused." in page and "out of" not in page, path


# --- M2-07 and the tap-target gaps: help text and Show on a touch screen -----------------

@pytest.mark.django_db(transaction=True)
def test_on_a_touch_screen_help_is_readable_and_show_and_forgot_stand_apart_from_the_box(site):
    page = site("/accounts/login/", PHONE_390)
    gaps = page.evaluate("""() => {
        const r = s => document.querySelector(s).getBoundingClientRect();
        const box = r('#id_password');
        return [r('.with-reveal button').left - box.right, r('.field .help a').top - box.bottom];
    }""")
    assert all(gap >= 8 for gap in gaps), gaps
    page.goto(site.url + "/accounts/signup/")
    sizes = page.evaluate("[...document.querySelectorAll('main .field .help')].map(e => parseFloat(getComputedStyle(e).fontSize))")
    assert sizes and min(sizes) >= 15


# --- The "Confirm It's You" code email says where the request came from, in full ----------

@pytest.mark.django_db
def test_the_confirm_its_you_email_gives_browser_ip_address_and_time():
    from django.core import mail

    from tests.test_recheck_ux import ask_for_a_code, social_only

    _, browser = social_only()
    ask_for_a_code(browser)
    body = mail.outbox[-1].body
    assert "Where the request came from:" in body
    assert "- IP Address: 127.0.0.1" in body
    assert re.search(r"- Time: \d{1,2} \w+ \d{4}, \d\d:\d\d UTC", body)
