"""The audit of 2026-11-23, in a browser: what a person sees (X-01, X-02, X-03, X-05, X-08,
R-22), and the five-second wait on the button that submits an emailed code."""
import re
import time

import pytest
from playwright.sync_api import Page, expect

from .conftest import PASSWORD, dummy_sign_in, new_uid, page_faults, reenter_password, sign_out, submit, totp, watch_for_errors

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

def register_from_the_app(page: Page, reference_client, person):
    page.goto(reference_client + "/")
    page.get_by_role("link", name=re.compile("Sign in with PC Account")).click()
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))
    expect(page.locator("main .lede")).to_have_text("Sign in to Reference Client with your PC account.")
    page.get_by_role("link", name="Register").click()
    fill_register(page, person)
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")


def test_registering_on_the_way_into_an_app_the_code_carries_straight_on(page: Page, base_url, reference_client, person, mail):
    """Ketura, 2026-11-24: one uninterrupted flow back to the app, no link to follow."""
    register_from_the_app(page, reference_client, person)
    button = page.locator("#verification-code-form button[type=submit]")
    expect(button).to_be_disabled()  # the five seconds since the email went
    expect(page.locator("#verification-code-form")).to_contain_text("carry straight on to")
    code = mail.link(person.email, r"(?m)^ {4}\d{6}\r?$").strip()
    page.fill("#id_verification_code", code)
    expect(button).to_be_enabled(timeout=7000)
    button.click()
    expect(page).to_have_url(re.compile("^" + re.escape(reference_client)))
    expect(page.locator("body")).to_contain_text(person.username)


def test_registering_on_the_way_into_an_app_the_link_ends_in_the_app_too(page: Page, base_url, reference_client, person, mail):
    register_from_the_app(page, reference_client, person)
    # The link from the same email, opened in the same browser
    page.goto(mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+"))
    expect(page.locator("main")).to_contain_text(person.email)
    submit(page)
    expect(page).to_have_url(re.compile("^" + re.escape(reference_client)))
    expect(page.locator("body")).to_contain_text(person.username)


def test_registering_here_directly_shows_no_code_box(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/signup/")
    fill_register(page, person)
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")
    expect(page.locator("#verification-code-form")).to_have_count(0)
    _, text = mail.latest(person.email)
    assert "Your code" not in text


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
    # Not the browser that registered, so the account's password is asked before Confirm works
    expect(phone.locator("main")).to_contain_text(f"enter the password of {person.username}")
    phone.fill("#id_password", person.password)
    phone.locator("main form button[type=submit]").click()
    # The password was theirs: confirmed, and the phone is signed in
    expect(phone).to_have_url(base_url + "/")
    expect(phone.locator("h1")).to_have_text("Profile")
    assert not page_faults(errors)
    # The tab that was waiting moves on by itself, signed in, with nothing pressed
    expect(page).to_have_url(base_url + "/", timeout=20000)
    expect(page.locator("h1")).to_have_text("Profile")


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
    # (shown only where there is no mouse: this desktop browser is merely narrow, so it is in the page but hidden)
    expect(link).to_have_count(1)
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
    assert not page_faults(errors)


def test_any_other_stale_form_gets_the_sites_own_page_and_a_way_back(page: Page, base_url, member):
    page.goto(base_url + "/accounts/password/change/")
    page.context.clear_cookies(name="csrftoken")
    page.fill("#id_oldpassword", PASSWORD)
    page.fill("#id_password1", "another pass phrase entirely")
    page.fill("#id_password2", "another pass phrase entirely")
    submit(page)
    expect(page.locator("h1")).to_have_text("That Page Was Out Of Date")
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
    page.get_by_role("button", name="Email Me A Code Instead").click()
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


# --- X-06, X-07, M-09, M-10: phones --------------------------------------------------------------

LANDSCAPE = {"width": 844, "height": 390}
SECTIONS = ["Profile", "PC Accounts", "Email Addresses", "Password", "Connected Logins", "Two-Factor Authentication", "Sessions"]


def no_sideways_scroll(page: Page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), page.url


def test_a_phone_held_sideways_scrolls_like_a_phone(page: Page, base_url, member):
    page.set_viewport_size(LANDSCAPE)
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/signup/")
    expect(page.locator(".pillar").first).to_be_hidden()
    # The page itself scrolls (so the header goes away, and the browser's own bars can collapse)
    assert page.evaluate("document.documentElement.scrollHeight > window.innerHeight")
    page.locator("#id_password2").scroll_into_view_if_needed()
    assert page.evaluate("window.scrollY > 0")
    box = page.locator("#id_password2").bounding_box()
    assert 0 <= box["y"] and box["y"] + box["height"] <= LANDSCAPE["height"]
    # Nothing but the page scrolls: the header is not pinned over the form
    assert page.locator("header").first.bounding_box()["y"] < 0
    no_sideways_scroll(page)


def test_on_a_tall_wide_screen_the_bars_still_stay_put(page: Page, base_url, member):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(base_url + "/accounts/sessions/")
    assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight")
    expect(page.locator(".pillar")).to_have_count(0)  # (a manage page has none)
    sign_out(page, base_url)
    expect(page.locator(".pillar").first).to_be_visible()


@pytest.mark.parametrize("width", [320, 390])
def test_every_section_of_the_account_is_one_press_away_on_a_phone(page: Page, base_url, member, width):
    """The sections fold behind one button that names the one shown; pressing it shows all
    seven, none off the side (the old phone menu hid four of them with no hint, X-07)."""
    page.set_viewport_size({"width": width, "height": 740})
    for path, current in (("/accounts/2fa/", "Two-Factor Authentication"), ("/accounts/sessions/", "Sessions"), ("/username/", "Profile")):
        page.goto(base_url + path)
        toggle = page.locator("nav.side .side-toggle")
        expect(toggle).to_contain_text(current)
        expect(toggle).to_have_attribute("aria-expanded", "false")
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "true")
        for name in SECTIONS:
            link = page.locator("nav.side").get_by_role("link", name=name, exact=True)
            box = link.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 0.5, (path, name, box)
        expect(page.locator("nav.side a[aria-current=page]")).to_have_text(current)
        no_sideways_scroll(page)


@pytest.mark.parametrize("width", [320, 390])
def test_tables_are_lists_on_a_phone_with_nothing_off_the_side(page: Page, base_url, member, width):
    page.set_viewport_size({"width": width, "height": 740})
    for path, must_see in (("/accounts/sessions/", "This Browser"), ("/accounts/email/", member.email)):
        page.goto(base_url + path)
        no_sideways_scroll(page)
        table = page.locator("main table").first
        assert table.evaluate("el => el.scrollWidth <= el.clientWidth + 1 && el.parentElement.scrollWidth <= el.parentElement.clientWidth + 1"), path
        # In a cell: the column heading "This Browser?" is there for screen readers only, and
        # where its hidden box lands depends on the width of the letters.
        seen = page.locator("main table td").get_by_text(must_see, exact=False).first
        box = seen.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width + 0.5, (path, box)
    # Each value says which column it is
    page.goto(base_url + "/accounts/sessions/")
    labels = page.locator("main tbody tr").first.locator("td[data-label]").evaluate_all("cells => cells.map(c => getComputedStyle(c, '::before').content)")
    assert len(labels) >= 3 and all(label.strip('"').endswith(": ") for label in labels), labels


def test_passwords_can_be_shown_while_typing(page: Page, base_url, person):
    page.set_viewport_size({"width": 360, "height": 740})
    page.goto(base_url + "/accounts/signup/")
    toggles = page.locator("main .with-reveal button")
    expect(toggles).to_have_count(2)
    page.fill("#id_password1", "a pass phrase to look at")
    expect(page.locator("#id_password1")).to_have_attribute("type", "password")
    toggles.first.click()
    expect(page.locator("#id_password1")).to_have_attribute("type", "text")
    expect(toggles.first).to_have_text("Hide")
    expect(toggles.first).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#id_password2")).to_have_attribute("type", "password")  # each box has its own
    toggles.first.click()
    expect(page.locator("#id_password1")).to_have_attribute("type", "password")
    expect(page.locator("#id_password1")).to_have_value("a pass phrase to look at")
    no_sideways_scroll(page)
    # Never sent in the clear state: pressing Register hides it again first
    toggles.first.click()
    page.locator("main form button[type=submit]").first.click()
    page.goto(base_url + "/accounts/login/")
    expect(page.locator("main .with-reveal button")).to_have_count(1)
