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


# --- M3-04 / M4: after a wrong password the cursor is in the password box ----------------

@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("device", [PHONE_390, DESKTOP], ids=["phone", "desktop"])
def test_after_a_wrong_password_the_cursor_is_in_the_password_box_described_by_the_message(site, device):
    make_user("frodo")
    page = site("/accounts/login/", device)
    page.fill("#id_login", "frodo")
    page.fill("#id_password", "not the password")
    page.locator("main button[type=submit]").first.click()
    page.wait_for_load_state()
    page.wait_for_timeout(150)
    # On a phone, the cursor left in the box keeps the keyboard up for the next try
    assert page.evaluate("document.activeElement.id") == "id_password"
    # ...and a screen reader, arriving in the box, is read the message with it
    described = page.evaluate("""() => (document.activeElement.getAttribute('aria-describedby') || '')
        .split(' ').map(id => document.getElementById(id)).filter(Boolean).map(el => el.textContent).join(' ')""")
    assert "That username or password is not correct." in described
    message = page.locator("main .errorlist.nonfield").bounding_box()
    box = page.locator("#id_password").bounding_box()
    height = page.viewport_size["height"]
    assert 0 <= message["y"] and box["y"] + box["height"] <= height  # both in view


@pytest.mark.django_db(transaction=True)
def test_a_message_on_a_form_with_two_password_boxes_still_takes_the_focus_itself(site, settings):
    # Register's "That was quick!" is not about "the" password: the message keeps the focus,
    # for a screen reader to read it (U-12)
    settings.SIGNUP_MIN_SECONDS = 30
    page = site("/accounts/signup/", DESKTOP)
    page.fill("#id_username", "sam")
    page.fill("#id_email", "sam@example.com")
    page.fill("#id_display_name", "Sam")
    page.fill("#id_password1", "a long enough passphrase 42")
    page.fill("#id_password2", "a long enough passphrase 42")
    page.locator("main form button[type=submit]").first.click()  # well inside two seconds
    page.wait_for_load_state()
    page.wait_for_timeout(150)
    assert "That was quick!" in page.locator("main .errorlist.nonfield").inner_text()
    assert page.evaluate("document.activeElement.matches('.errorlist.nonfield')")


# --- M2-02: the section list on a phone ----------------------------------------------------

@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("device", [PHONE_320, PHONE_390], ids=["320", "390"])
def test_on_a_phone_the_sections_fold_behind_one_button_that_names_the_one_shown(site, device):
    make_user("frodo")
    page = site("/accounts/email/", device, signed_in_as="frodo")
    page.wait_for_timeout(100)
    height = page.viewport_size["height"]
    toggle = page.locator("nav.side .side-toggle")
    assert toggle.is_visible() and toggle.get_attribute("aria-expanded") == "false"
    assert "Email Addresses" in toggle.inner_text()
    assert page.locator("nav.side a").first.is_hidden()
    # The page's heading starts within the first fifth of the screen at 320x568 (it was at
    # 215 px, under 34% of header and sections)
    heading = page.locator("main h1").bounding_box()
    assert heading["y"] < 0.25 * height, heading
    # Pressed, every section is there, inside the screen, the current one marked
    toggle.tap()
    assert toggle.get_attribute("aria-expanded") == "true"
    for link in page.locator("nav.side a").all():
        box = link.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"] + 0.5
        assert box["height"] >= 44 - 0.5
    assert page.locator("nav.side a[aria-current=page]").inner_text() == "Email Addresses"
    page.locator("nav.side a[href='/accounts/sessions/']").tap()
    page.wait_for_load_state()
    assert "Sessions" in page.locator("nav.side .side-toggle").inner_text()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.django_db(transaction=True)
def test_on_a_computer_the_section_list_is_open_and_has_no_button(site):
    make_user("frodo")
    page = site("/accounts/email/", DESKTOP, signed_in_as="frodo")
    assert page.locator("nav.side .side-toggle").is_hidden()
    assert all(link.is_visible() for link in page.locator("nav.side a").all())


# --- M-15, M4-08, U2-21: the admin on a phone, and its labels -----------------------------

ADMIN_PHONE = {"viewport": {"width": 360, "height": 740}, "has_touch": True, "is_mobile": True}


@pytest.fixture
def admin_page(live_server, chrome):  # noqa: F811
    """Open admin pages as a superuser past two-factor, at a given size."""
    from django.conf import settings

    from tests.test_hardening import staff_browser

    cookie = staff_browser().cookies[settings.SESSION_COOKIE_NAME].value
    contexts = []

    def open_page(path, device):
        context = chrome.new_context(**device)
        contexts.append(context)
        context.add_cookies([{"name": settings.SESSION_COOKIE_NAME, "value": cookie, "url": live_server.url}])
        page = context.new_page()
        page.goto(live_server.url + path)
        page.wait_for_timeout(100)
        return page

    yield open_page
    for context in contexts:
        context.close()


def _no_sideways_scroll(page):
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.django_db(transaction=True)
def test_on_a_phone_the_user_list_is_cards_with_named_values_and_nothing_off_the_side(admin_page):
    make_user("a_thirty_letter_username_abcde", display_name="Someone With A Long Name")
    page = admin_page("/admin/accounts/user/", ADMIN_PHONE)
    assert _no_sideways_scroll(page)
    results = page.locator(".results")
    assert results.evaluate("el => el.scrollWidth <= el.clientWidth + 1")  # was 867 in 330
    row = page.locator("#result_list tbody tr", has_text="a_thirty_letter_username_abcde")
    labels = row.locator("td[data-label]").evaluate_all("cells => cells.map(c => getComputedStyle(c, '::before').content)")
    assert '"Display Name: "' in labels and any("Email" in label for label in labels), labels
    # The picker for actions does not make iOS zoom, and can be hit
    select = page.locator("#changelist .actions select")
    assert select.evaluate("el => getComputedStyle(el).fontSize") == "16px"
    assert select.bounding_box()["height"] >= 44 - 0.5


@pytest.mark.django_db(transaction=True)
def test_on_a_phone_an_accounts_page_has_save_near_the_top_and_only_there_on_a_phone(admin_page):
    frodo = make_user("frodo")
    page = admin_page(f"/admin/accounts/user/{frodo.pk}/change/", ADMIN_PHONE)
    top = page.locator(".save-on-top input[type=submit]")
    assert top.is_visible() and top.bounding_box()["y"] < 740  # on the first screen
    assert page.locator("input[name=_save]").count() == 1  # the foot's stays the only _save
    page.fill("#id_display_name", "Frodo Of The Shire")
    top.tap()
    page.wait_for_url("**/admin/accounts/user/")  # Django's plain Save: back to the list
    assert "was changed successfully" in page.locator(".messagelist").inner_text()
    frodo.refresh_from_db()
    assert frodo.display_name == "Frodo Of The Shire"
    wide = admin_page(f"/admin/accounts/user/{frodo.pk}/change/", DESKTOP)
    assert wide.locator(".save-on-top input").is_hidden()


@pytest.mark.django_db(transaction=True)
def test_on_a_phone_the_action_pages_boxes_and_the_delete_buttons_can_be_hit(admin_page):
    frodo = make_user("frodo")
    page = admin_page(f"/admin/accounts/user/{frodo.pk}/replace-email/", ADMIN_PHONE)
    assert page.locator("#id_email").bounding_box()["height"] >= 44 - 0.5  # was 32
    page = admin_page(f"/admin/accounts/user/{frodo.pk}/delete/", ADMIN_PHONE)
    for button in (page.locator("form input[type=submit]"), page.locator("form a.cancel-button")):
        assert button.bounding_box()["height"] >= 44 - 0.5  # was 35
        assert button.evaluate("el => getComputedStyle(el).fontSize") == "16px"  # was 13px


@pytest.mark.django_db(transaction=True)
def test_the_admins_labels_are_shown_in_title_case(admin_page):
    frodo = make_user("frodo")
    page = admin_page(f"/admin/accounts/user/{frodo.pk}/change/", DESKTOP)
    for selector in ("label[for=id_display_name]", ".field-date_joined label", ".field-username_changed_at label", ".submit-row input[name=_continue]"):
        assert page.locator(selector).first.evaluate("el => getComputedStyle(el).textTransform") == "capitalize", selector
    # ...and the words a person reads say "Date Joined", not "Date joined"
    assert "Date Joined" in page.locator(".field-date_joined label").inner_text()
    page = admin_page("/admin/accounts/user/", DESKTOP)
    assert "Staff Status" in page.locator("#result_list thead").inner_text()


# --- M4-08: two-factor set-up after the key waited too long ------------------------------

@pytest.mark.django_db
def test_a_code_for_a_key_that_has_expired_is_told_the_key_changed():
    from unittest import mock

    from tests.test_recheck_ux import activate_page, current_code

    browser = signed_in_browser()
    _, shown = activate_page(browser)
    code = current_code(shown)
    with mock.patch("accounts.mfa_adapter.PENDING_KEY_SECONDS", -1):  # as if the hour had passed
        page = _text(browser.post("/accounts/2fa/totp/activate/", {"code": code}))
    assert "The key on this page is a new one: the one your app was given has expired." in page
    # A plain wrong code, with the key still waiting, is only that
    _, shown = activate_page(browser)
    page = _text(browser.post("/accounts/2fa/totp/activate/", {"code": "000000" if current_code(shown) != "000000" else "111111"}))
    assert "That code isn't right." in page and "is a new one" not in page


# --- U4, "Also seen" ----------------------------------------------------------------------

@pytest.mark.django_db
def test_a_replaced_sign_ups_page_is_headed_with_what_happened():
    from tests.test_pass3_verify import PAGE, three_sign_ups

    first, _ = three_sign_ups("shared@example.org")
    page = _text(first.get(PAGE))
    assert re.search(r"<h1>\s*This Sign-Up Was Replaced\s*</h1>", page)
    assert "<title>This Sign-Up Was Replaced" in page and "Verify Your Email Address" not in page


@pytest.mark.django_db
def test_the_waiting_page_is_still_headed_verify_your_email_address(client):
    from tests.helpers import sign_up

    sign_up(client)
    page = _text(client.get("/accounts/confirm-email/"))
    assert re.search(r"<h1>\s*Verify Your Email Address\s*</h1>", page)


def test_favicon_ico_is_the_sites_icon_not_a_404(client):
    response = client.get("/favicon.ico")
    assert response.status_code == 302 and re.search(r"/favicon(\.[0-9a-f]+)?\.svg$", response["Location"])
