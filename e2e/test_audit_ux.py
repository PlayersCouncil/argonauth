"""The audit of 2026-11-23, in a browser: what a person sees (X-01, X-02, X-03, X-05, X-08,
R-22), and the five-second wait on the button that submits an emailed code."""
import re
import time

import pytest
from playwright.sync_api import Page, expect

from .conftest import PASSWORD, dummy_sign_in, new_uid, reenter_password, sign_out, submit, totp, watch_for_errors

PHONE = {"width": 360, "height": 740}


def fill_register(page: Page, person):
    page.fill("#id_username", person.username)
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)


# --- X-01 ------------------------------------------------------------------------------------

def test_a_sign_up_sent_at_once_comes_back_and_pressing_register_again_finishes_it(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/signup/")
    fill_register(page, person)
    submit(page)  # well inside two seconds, as a password manager would
    expect(page.locator("main .errorlist")).to_contain_text("That was quick!")
    expect(page.locator("#id_username")).to_have_value(person.username)
    expect(page.locator("#id_email")).to_have_value(person.email)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")
    assert mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+")


# --- X-03 and R-22 -----------------------------------------------------------------------------

def test_registering_on_the_way_into_an_app_ends_in_the_app(page: Page, base_url, reference_client, person, mail):
    page.goto(reference_client + "/")
    page.get_by_role("link", name=re.compile("Sign in with PC Account")).click()
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))
    page.get_by_role("link", name="Register").click()
    fill_register(page, person)
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")
    # The link from the email, opened in the same browser
    page.goto(mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+"))
    expect(page.locator("main")).to_contain_text(person.email)
    submit(page)
    expect(page).to_have_url(re.compile("^" + re.escape(reference_client)))
    expect(page.locator("body")).to_contain_text(person.username)


def test_verifying_on_another_device_moves_the_waiting_tab_on(page: Page, base_url, person, mail, elsewhere):
    page.goto(base_url + "/accounts/signup/")
    fill_register(page, person)
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")
    expect(page.locator("main")).to_contain_text("Opened the link on another device?")
    # The phone: verifies, and is not signed in by the link
    phone = elsewhere
    errors = watch_for_errors(phone)
    phone.goto(mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+"))
    phone.locator("main form button[type=submit]").click()
    expect(phone).to_have_url(re.compile(r"/accounts/login/"))
    assert not [e for e in errors if "status of 4" not in e]
    # The tab that was waiting
    page.reload()
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    expect(page.locator(".messages")).to_contain_text("Your email address is verified. Sign in to carry on.")


def test_someone_elses_verification_link_signs_nobody_out_by_being_opened(page: Page, base_url, member, mail, elsewhere):
    other = elsewhere
    other.goto(base_url + "/accounts/signup/")
    stranger = type(member)()
    fill_register(other, stranger)
    time.sleep(2.2)
    other.locator("main form button[type=submit]").first.click()
    link = mail.link(stranger.email, r"http://\S+/accounts/confirm-email/\S+")
    page.goto(link)
    expect(page.locator("main .notice")).to_contain_text(f"signed in as {member.username}")
    page.goto(base_url + "/")
    expect(page.locator("h1")).to_have_text("Profile")  # still signed in


# --- X-02 --------------------------------------------------------------------------------------

@pytest.mark.parametrize("width", [320, 390])
def test_two_factor_can_be_set_up_on_the_phone_that_holds_the_app(page: Page, base_url, member, width):
    page.set_viewport_size({"width": width, "height": 740})
    page.goto(base_url + "/accounts/2fa/")
    page.get_by_role("link", name="Activate").click()
    reenter_password(page)
    key = page.locator("#authenticator_secret")
    secret = key.input_value()
    assert re.fullmatch(r"[A-Z2-7]{32}", secret)
    # All of the key is on show: nothing cut off, nothing to scroll
    assert key.evaluate("el => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight")
    assert key.is_enabled() and key.get_attribute("readonly") is not None
    # A link the phone hands to the authenticator app
    link = page.locator("#authenticator_link")
    expect(link).to_be_visible()
    assert link.get_attribute("href").startswith("otpauth://totp/") and f"secret={secret}" in link.get_attribute("href")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.fill("#id_code", totp(secret))
    submit(page)
    if page.locator("#authenticator_secret").count():
        page.fill("#id_code", totp(secret))
        submit(page)
    expect(page.locator("h1")).to_contain_text("Recovery Codes")


# --- X-05 --------------------------------------------------------------------------------------

def test_signing_in_from_a_second_tab_after_the_first_just_carries_on(page: Page, base_url, member):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/?next=/accounts/email/")
    second = page.context.new_page()
    errors = watch_for_errors(second)
    second.goto(base_url + "/accounts/login/")
    page.fill("#id_login", member.username)
    page.fill("#id_password", member.password)
    submit(page)
    expect(page).to_have_url(base_url + "/accounts/email/")
    # The second tab's form is stale now: no bare "CSRF verification failed" page
    second.fill("#id_login", member.username)
    second.fill("#id_password", member.password)
    second.locator("main form button[type=submit]").first.click()
    expect(second.locator("h1")).to_have_text("Profile")
    assert not [e for e in errors if "status of 4" not in e]


def test_any_other_stale_form_gets_the_sites_own_page_and_a_way_back(page: Page, base_url, member):
    page.goto(base_url + "/accounts/password/change/")
    page.context.clear_cookies(name="csrftoken")
    page.fill("#id_oldpassword", PASSWORD)
    page.fill("#id_password1", "another pass phrase entirely")
    page.fill("#id_password2", "another pass phrase entirely")
    submit(page)
    expect(page.locator("h1")).to_have_text("That page was out of date")
    expect(page.locator("header")).to_be_visible()  # the site's own page, not Django's
    page.get_by_role("link", name="Open The Page Again").click()
    expect(page).to_have_url(re.compile(r"/accounts/(password/change|login)/"))


# --- X-08 --------------------------------------------------------------------------------------

def test_a_stylesheet_that_fails_leaves_a_bare_page_not_a_blank_one(browser, base_url):
    context = browser.new_context()
    page = context.new_page()
    page.route(re.compile(r"/static/argonauth(\.[0-9a-f]+)?\.css"), lambda route: route.abort())
    page.goto(base_url + "/accounts/login/")
    expect(page.locator("#id_login")).to_be_visible(timeout=2500)
    context.close()


def test_a_stylesheet_that_never_answers_stops_hiding_the_page_after_three_seconds(browser, base_url):
    context = browser.new_context()
    page = context.new_page()
    page.route(re.compile(r"/static/argonauth(\.[0-9a-f]+)?\.css"), lambda route: None)  # held for ever
    started = time.time()
    page.goto(base_url + "/accounts/login/", wait_until="commit")
    expect(page.locator("#id_login")).to_be_visible(timeout=6000)
    assert 2.5 < time.time() - started < 6
    context.close()


# --- The button that submits an emailed code ---------------------------------------------------

def test_the_code_button_waits_five_seconds_from_the_email_and_no_longer(page: Page, base_url, member, mail):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    page.locator("button[data-provider=dummy]").click()
    dummy_sign_in(page, new_uid(), member.email)
    expect(page.locator("h1")).to_have_text("You Already Have An Account")
    page.get_by_role("button", name="Email me a code instead").click()
    sent = time.time()
    button = page.locator("#connect-code-form button[type=submit]")
    expect(button).to_be_disabled()
    expect(button).to_have_text(re.compile(r"^Connect .+ \([1-5]\)$"))
    expect(button).to_be_enabled(timeout=7000)
    assert 3.5 < time.time() - sent < 7.5
    expect(button).to_have_text(re.compile(r"^Connect [^()]+$"))
    # Coming back to the page later: an ordinary button from the start
    page.reload()
    expect(button).to_be_enabled()
    code = mail.link(member.email, r"\b\d{6}\b", subject_contains="code")
    page.fill("#id_code-code", code)
    button.click()
    expect(page.locator("h1")).to_have_text("Profile")
