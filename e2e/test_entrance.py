import re
import time

import pytest
from playwright.sync_api import Page, expect

from .conftest import PASSWORD, pick_language, sign_in, sign_out, sign_up, submit


def test_sign_up_verify_sign_in(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/login/")
    tabs = page.locator("nav.tabs a")
    expect(tabs).to_have_text(["Sign In", "Register"])
    expect(page.locator("nav.tabs a[aria-current=page]")).to_have_text("Sign In")
    tabs.nth(1).click()
    expect(page.locator("nav.tabs a[aria-current=page]")).to_have_text("Register")
    page.fill("#id_username", person.username)
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")

    # Not usable until the address is verified
    sign_in(page, base_url, person.username, person.password)
    expect(page).not_to_have_url(base_url + "/")

    page.goto(mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+"))
    expect(page.locator("main")).to_contain_text(person.email)
    submit(page)

    sign_in(page, base_url, person.username, person.password)
    expect(page.locator("h1")).to_have_text("Profile")
    expect(page.locator(".top-user")).to_have_text(person.display_name)


def test_sign_in_by_email_and_sign_out(page: Page, base_url, member):
    page.get_by_role("link", name="Sign Out").click()
    submit(page)  # the confirmation
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next=/"))

    sign_in(page, base_url, member.email.upper(), member.password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_wrong_password_says_so_without_saying_which_part_was_wrong(page: Page, base_url, member):
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, "not the password at all")
    expect(page.locator(".errorlist")).to_be_visible()
    error = page.locator(".errorlist").inner_text()
    sign_in(page, base_url, "nobody_by_this_name", "not the password at all")
    assert page.locator(".errorlist").inner_text() == error


def test_sign_up_refuses_bad_usernames_and_short_passwords(page: Page, base_url, person):
    page.goto(base_url + "/accounts/signup/")
    page.fill("#id_username", "has spaces")
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", "short")
    page.fill("#id_password2", "short")
    time.sleep(2.2)
    submit(page)
    expect(page.locator("nav.tabs a[aria-current=page]")).to_have_text("Register")
    expect(page.locator(".field.has-error")).to_have_count(2)
    expect(page.locator("main")).to_contain_text("letters, digits, underscore and hyphen")
    expect(page.locator("main")).to_contain_text("at least 12 characters")


def test_sign_up_with_a_taken_address_looks_exactly_like_success(page: Page, base_url, member, mail):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/signup/")
    page.fill("#id_username", member.username + "x")
    page.fill("#id_email", member.email)
    page.fill("#id_display_name", "Someone Else")
    page.fill("#id_password1", PASSWORD)
    page.fill("#id_password2", PASSWORD)
    time.sleep(2.2)
    submit(page)
    # The same page a fresh address gets. (The owner is emailed; that is tested without a browser.)
    expect(page.locator("h1")).to_contain_text("Verify")
    expect(page.locator("main")).not_to_contain_text("already")


def test_the_honeypot_is_out_of_sight_and_a_filled_one_gets_the_usual_page(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/signup/")
    trap = page.locator("input[name=website]")
    expect(trap).to_have_count(1)
    box = trap.bounding_box()
    assert box is None or box["x"] < 0, "the honeypot is on screen"
    page.fill("#id_username", person.username)
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)
    trap.evaluate("el => el.value = 'http://spam.example'")
    time.sleep(2.2)
    submit(page)
    expect(page.locator("h1")).to_contain_text("Verify")
    assert mail.count(person.email) == 0
    sign_in(page, base_url, person.username, person.password)
    expect(page.locator(".errorlist")).to_be_visible()


def test_a_form_sent_faster_than_a_person_could_fill_it_creates_nothing(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/signup/")
    page.fill("#id_username", person.username)
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)
    submit(page)  # no pause
    # Shown again with a sentence, not answered with a pretended success (e2e/test_audit_ux.py goes on from here)
    expect(page.locator("main .errorlist")).to_contain_text("That was quick!")
    assert mail.count(person.email) == 0


def test_reset_password(page: Page, base_url, member, mail):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    page.get_by_role("link", name="Forgot your password?").click()
    page.fill("#id_email", member.email)
    submit(page)
    page.goto(mail.link(member.email, r"http://\S+/accounts/password/reset/key/\S+", subject="Reset Your Password"))
    new_password = "an entirely different passphrase 7"
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator(".errorlist")).to_be_visible()
    sign_in(page, base_url, member.username, new_password)
    expect(page.locator("h1")).to_have_text("Profile")
    # "Your password was reset" security email
    mail.latest(member.email, subject="Password Reset")


def test_reset_for_an_unknown_address_looks_the_same(page: Page, base_url, mail):
    page.goto(base_url + "/accounts/password/reset/")
    page.fill("#id_email", "nobody.at.all.e2e@example.com")
    submit(page)
    expect(page).to_have_url(re.compile(r"/accounts/password/reset/done/"))


def test_signed_out_visitor_picks_a_language(page: Page, base_url):
    page.goto(base_url + "/accounts/login/")
    picker = page.locator(".lang")
    expect(picker.locator("summary")).to_have_text(re.compile(r"^\s*Language\s+EN\s*$"))  # "Language" is for a screen reader
    expect(picker.locator("button").first).to_be_hidden()  # closed until asked for
    pick_language(page, "fr")  # choosing is the action; there is no Change button
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    expect(page.locator("main label[for=id_password]")).to_have_text("Mot de passe")
    expect(picker.locator("summary")).to_contain_text("FR")
    expect(picker.locator("button[aria-current]")).to_have_text("Français")


def test_the_language_picker_closes_as_a_menu_does(page: Page, base_url):
    page.goto(base_url + "/accounts/login/")
    summary, choices = page.locator(".lang summary"), page.locator(".lang-choices")
    summary.click()
    expect(choices).to_be_visible()
    # It hangs from the picker's right edge, inside the window
    box, window = choices.bounding_box(), page.viewport_size
    assert box["x"] >= 0 and box["x"] + box["width"] <= window["width"], box
    page.keyboard.press("Escape")
    expect(choices).to_be_hidden()
    expect(summary).to_be_focused()
    summary.click()
    page.locator("main p.lede").click()  # anywhere else
    expect(choices).to_be_hidden()
    # By keyboard: opened with Enter, walked with Tab, and closed once the keyboard has left it
    summary.focus()
    page.keyboard.press("Enter")
    expect(choices).to_be_visible()
    page.keyboard.press("Tab")
    expect(choices.locator("button").first).to_be_focused()
    page.locator("#id_login").focus()
    expect(choices).to_be_hidden()


def test_signed_in_the_picker_changes_the_account_s_language(page: Page, base_url, member, elsewhere):
    page.goto(base_url + "/accounts/email/")
    pick_language(page, "de")
    expect(page).to_have_url(re.compile(r"/accounts/email/$"))  # back on the page it was chosen on
    expect(page.locator(".lang summary")).to_contain_text("DE")
    # The account's, not this browser's: the profile's field has it, and so has another browser
    page.goto(base_url + "/")
    expect(page.locator("#id_language")).to_have_value("de")
    sign_in(elsewhere, base_url, member.username, member.password)
    expect(elsewhere.locator("html")).to_have_attribute("lang", "de")
    # On a phone the header keeps its two rows: the picker ends the second, after the name
    for width in (320, 360):
        page.set_viewport_size({"width": width, "height": 740})
        page.reload()
        lang, name = page.locator(".lang summary").bounding_box(), page.locator(".top-user").bounding_box()
        out, brand = page.locator(".top .sign-out").bounding_box(), page.locator(".top .brand").bounding_box()
        middle = lambda box: box["y"] + box["height"] / 2  # noqa: E731
        assert abs(middle(out) - middle(brand)) < 8 and abs(middle(lang) - middle(name)) < 8, (width, brand, out, name, lang)
        assert middle(name) > middle(brand) + 10 and lang["x"] > name["x"] and lang["x"] + lang["width"] <= width, (width, name, lang)
        page.locator(".lang summary").click()
        box = page.locator(".lang-choices").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width, (width, box)


# --- Second round of cases (the test-case sheet, ENT-12 onwards) --------------------

LOCKOUT_SECONDS = 20  # docker/.env.local.example: ARGONAUTH_LOCKOUT_SECONDS, ARGONAUTH_RESEND_SECONDS
REGISTER_FIELDS = ("username", "email", "display_name", "password1", "password2")


def fill_register(page: Page, person, **change):
    values = {"username": person.username, "email": person.email, "display_name": person.display_name,
              "password1": person.password, "password2": person.password, **change}
    for name in REGISTER_FIELDS:
        page.fill(f"#id_{name}", values[name])
    time.sleep(2.2)
    submit(page)


def test_register_needs_every_field_and_matching_passwords(page: Page, base_url, person, mail):
    """ENT-12"""
    page.goto(base_url + "/accounts/signup/")
    for missing in REGISTER_FIELDS:
        fill_register(page, person, **{missing: ""})
        expect(page.locator("h1")).to_have_text("Register")
        expect(page.locator(f".field.has-error:has(#id_{missing})")).to_contain_text("required")
    fill_register(page, person, password2=person.password + "x")
    expect(page.locator(".field.has-error:has(#id_password2)")).to_contain_text("same password")
    assert mail.count(person.email) == 0
    # Nothing was made along the way: the same details, complete, still register
    fill_register(page, person)
    expect(page.locator("h1")).to_contain_text("Verify")


def test_markup_in_a_display_name_is_shown_as_text_everywhere(page: Page, base_url, person, mail, admin_page, reference_client):
    """ENT-13"""
    person.display_name = '<script>window.xss=1</script><b>Bold</b>'
    sign_up(page, base_url, person, mail)
    sign_in(page, base_url, person.username, person.password)

    def nothing_ran(p):
        assert p.evaluate("window.xss") is None
        assert p.locator("b", has_text="Bold").count() == 0

    expect(page.locator(".top-user")).to_have_text(person.display_name)
    expect(page.locator("#id_display_name")).to_have_value(person.display_name)
    nothing_ran(page)
    for path in ("/linked/", "/accounts/email/", "/accounts/sessions/"):
        page.goto(base_url + path)
        expect(page.locator(".top-user")).to_have_text(person.display_name)
        nothing_ran(page)

    # The admin: the list of users and the person's own page
    admin_page.goto(f"{base_url}/admin/accounts/user/?q={person.username}")
    expect(admin_page.locator("#result_list td.field-display_name")).to_have_text(person.display_name)
    nothing_ran(admin_page)
    admin_page.locator("#result_list th.field-username a").click()
    expect(admin_page.locator("#id_display_name")).to_have_value(person.display_name)
    nothing_ran(admin_page)

    # An app receives it exactly as typed, and the reference client shows it as text
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(r"/callback"))
    assert f'"display_name": {__import__("json").dumps(person.display_name)}' in page.locator("body").inner_text()
    nothing_ran(page)

    # Emails are plain text: there is no HTML part for anything to run in
    message = mail.message(person.email)
    assert message["HTML"] == ""


@pytest.mark.parametrize("target", ["https://evil.example/", "//evil.example/", "https:evil.example", "/\\evil.example"])
def test_sign_in_never_leaves_for_another_site(page: Page, base_url, member, target):
    """ENT-14"""
    sign_out(page, base_url)
    page.goto(f"{base_url}/accounts/login/?next={target}")
    page.fill("#id_login", member.username)
    page.fill("#id_password", member.password)
    submit(page)
    expect(page).to_have_url(base_url + "/")


def _wrong(browser, base_url, login):
    sign_in(browser, base_url, login, "not the password")
    expect(browser.locator(".field.has-error, .errorlist").first).to_be_visible()


def test_wrong_passwords_must_wait_longer_each_time_and_the_right_one_then_gets_in(page: Page, base_url, member, elsewhere):
    """ENT-15, as decided on 2026-11-24: no lockout. Three free tries, then a wait that
    doubles (1, 2, 4 ... 60 seconds), by the name typed and where it is typed from.
    `elsewhere` is a browser that has never signed in to this account."""
    fresh = elsewhere
    for n in range(3):
        _wrong(fresh, base_url, member.username)
        expect(fresh.locator("main")).not_to_contain_text("Too many")
    # The third wrong one starts the wait, and says so there and then
    expect(fresh.locator("main")).to_contain_text(re.compile(r"Try again in \d seconds?"))
    time.sleep(1.2)
    _wrong(fresh, base_url, member.username)  # the fourth: 2 seconds
    time.sleep(2.2)
    _wrong(fresh, base_url, member.username)  # the fifth: 4 seconds
    # Inside those 4 seconds even the right password is not looked at, and the page says that
    sign_in(fresh, base_url, member.username, member.password)
    expect(fresh.locator("h1")).not_to_have_text("Profile")
    expect(fresh.locator("main")).to_contain_text("We haven't checked that password.")
    expect(fresh.locator("main")).to_contain_text(re.compile(r"Too many wrong passwords\. Try again in \d+ seconds?, or use"))
    expect(fresh.locator("#id_password")).to_have_value(member.password)  # still in its box
    button = fresh.locator("main form button[type=submit]").first
    expect(button).to_be_disabled()
    expect(button).to_have_text(re.compile(r"^Sign In \(\d+\)$"))
    # The address is a name of its own: the wait on the username says nothing about it
    _wrong(fresh, base_url, member.email)
    expect(fresh.locator("main")).not_to_contain_text("We haven't checked")

    time.sleep(4.2)
    sign_in(fresh, base_url, member.username, member.password)
    expect(fresh.locator("h1")).to_have_text("Profile", timeout=5000)


def test_a_browser_that_has_signed_in_before_has_a_wait_of_its_own_at_the_name_it_signed_in_with(page: Page, base_url, member):
    """Decision 8: this browser has completed a sign-in to the account, so it is recognised
    for it, and its wrong passwords are counted against the browser. It is recognised at
    the one name that sign-in was typed with: at any other, the account's own included, it
    is treated as a stranger's browser is, so that the cookie tells whoever sits down at it
    nothing about which names are the account's (fourth pass, W-08)."""
    sign_out(page, base_url)
    for _ in range(3):
        _wrong(page, base_url, member.username)
    time.sleep(1.2)
    _wrong(page, base_url, member.username)  # 2 seconds, for this browser
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("main")).to_contain_text("We haven't checked that password.")
    # The account's other name shows no sign of that wait: it has a stranger's three free tries
    _wrong(page, base_url, member.email)
    expect(page.locator("main")).not_to_contain_text("We haven't checked")
    time.sleep(2.2)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("h1")).to_have_text("Profile", timeout=5000)


def test_a_signed_in_visitor_is_sent_on_from_sign_in_and_register(page: Page, base_url, member):
    """ENT-17"""
    for path in ("/accounts/login/", "/accounts/signup/"):
        page.goto(base_url + path)
        expect(page).to_have_url(base_url + "/")


def test_the_verification_email_can_be_sent_again_after_a_countdown(page: Page, base_url, person, mail):
    """ENT-18 (Ketura, 2026-11-23): a Send Again button that disables itself and counts down.
    The wait is a minute; 20 seconds on a dev machine (ARGONAUTH_RESEND_SECONDS in docker/.env)."""
    page.goto(base_url + "/accounts/signup/")
    fill_register(page, person)
    expect(page.locator("h1")).to_contain_text("Verify")
    first = mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+")

    again = page.locator("button[data-countdown]")
    expect(again).to_be_disabled()
    expect(again).to_have_text(re.compile(r"^Send Again \((\d+)\)$"))
    seconds = lambda: int(re.search(r"\d+", again.inner_text()).group(0))  # noqa: E731
    start = seconds()
    assert 15 <= start <= LOCKOUT_SECONDS, "is ARGONAUTH_RESEND_SECONDS=20 in docker/.env (see .env.local.example)?"
    time.sleep(3)
    assert start - 5 <= seconds() <= start - 2  # it is counting

    # Leaving and coming back does not reset it: signing in unverified lands on the same page, still waiting
    sign_in(page, base_url, person.username, person.password)
    expect(page.locator("h1")).to_contain_text("Verify")
    expect(again).to_be_disabled()
    assert seconds() <= start - 3
    assert mail.count(person.email) == 1  # and nothing more was sent meanwhile
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))  # still not in

    page.goto(base_url + "/accounts/confirm-email/")
    expect(again).to_be_enabled(timeout=(LOCKOUT_SECONDS + 3) * 1000)
    expect(again).to_have_text("Send Again")
    again.click()
    expect(page.locator(".messages")).to_contain_text(f"Verification email sent again to {person.email}.")
    expect(again).to_be_disabled()  # and it waits again
    mail.wait_for_count(person.email, 2)
    second = mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+")
    assert second != first
    page.goto(second)
    submit(page)
    sign_in(page, base_url, person.username, person.password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_send_again_gives_nothing_away_about_a_taken_address(page: Page, base_url, person, mail):
    """ENT-18 with ENT-05: registering with someone else's address shows the same page and the same button."""
    before = mail.count("frodo@example.com")
    person.email = "frodo@example.com"
    page.goto(base_url + "/accounts/signup/")
    fill_register(page, person)
    expect(page.locator("h1")).to_contain_text("Verify")
    again = page.locator("button[data-countdown]")
    expect(again).to_be_disabled()
    expect(again).to_have_text(re.compile(r"^Send Again \((\d+)\)$"))
    expect(again).to_be_enabled(timeout=(LOCKOUT_SECONDS + 3) * 1000)
    again.click()
    expect(page.locator(".messages")).to_contain_text("Verification email sent again to frodo@example.com.")
    expect(again).to_be_disabled()
    # The owner hears about it; no link in either email would verify anything
    mail.wait_for_count("frodo@example.com", before + 2)
    for message in mail.all("frodo@example.com")[:2]:
        assert "/accounts/confirm-email/" not in message["Text"]
    sign_in(page, base_url, person.username, person.password)  # no such account was made
    expect(page.locator("h1")).not_to_have_text("Profile")


def test_a_verification_link_verifies_only_its_own_account(page: Page, base_url, person, mail, elsewhere):
    """ENT-19"""
    page.goto(base_url + "/accounts/signup/")
    fill_register(page, person)
    link = mail.link(person.email, r"http://\S+/accounts/confirm-email/\S+")

    # Altered by a character
    broken = link.rstrip("/")[:-1] + ("a" if link.rstrip("/")[-1] != "a" else "b") + "/"
    page.goto(broken)
    expect(page.locator("main")).to_contain_text(re.compile("already been used, or has expired", re.I))
    expect(page.locator("main form button[type=submit]")).to_have_count(0)

    # Opened by someone signed in to a different account: frodo gains nothing
    sign_in(elsewhere, base_url, "frodo", "argonauth-dev-password")
    expect(elsewhere.locator("h1")).to_have_text("Profile")
    elsewhere.goto(link)
    expect(elsewhere.locator("main")).to_contain_text(person.email)
    submit(elsewhere)  # ...not even by pressing Confirm: it asks for that account's password
    expect(elsewhere.locator("main")).to_contain_text("Enter the account's password to confirm this address.")
    elsewhere.fill("#id_password", person.password)
    submit(elsewhere)
    # Whoever knows that password is that person: confirmed, and this browser is now theirs, not frodo's
    expect(elsewhere).to_have_url(base_url + "/")
    expect(elsewhere.locator(".top-user")).not_to_have_text("Frodo Baggins")
    sign_out(elsewhere, base_url)
    sign_in(elsewhere, base_url, "frodo", "argonauth-dev-password")
    elsewhere.goto(base_url + "/accounts/email/")
    expect(elsewhere.locator("table.rows")).to_be_visible()
    expect(elsewhere.locator("main")).not_to_contain_text(person.email)

    # It verified the account it was sent to, which can now sign in
    sign_in(page, base_url, person.username, person.password)
    page.goto(base_url + "/")
    expect(page.locator("h1")).to_have_text("Profile")
    # Opened a second time: it says what is so, not "expired"
    page.goto(link)
    expect(page.locator("main")).to_contain_text(f"{person.email} is confirmed")


def test_a_reset_link_works_once_and_not_when_altered(page: Page, base_url, member, mail):
    """ENT-20"""
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/password/reset/")
    page.fill("#id_email", member.email)
    submit(page)
    link = mail.link(member.email, r"http://\S+/accounts/password/reset/key/\S+")

    page.goto(link.rstrip("/")[:-1] + ("a" if link.rstrip("/")[-1] != "a" else "b") + "/")
    expect(page.locator("h1")).to_have_text("This Link Has Already Been Used Or Has Expired")
    expect(page.locator("#id_password1")).to_have_count(0)

    new_password = "a reset passphrase of length 7"
    page.goto(link)
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)
    page.goto(link)
    expect(page.locator("h1")).to_have_text("This Link Has Already Been Used Or Has Expired")
    sign_in(page, base_url, member.username, new_password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_resetting_the_password_signs_out_every_browser(page: Page, base_url, member, mail, elsewhere):
    """ENT-21 (Ketura, 2026-11-22: a password change ends all current logins)"""
    sign_in(elsewhere, base_url, member.username, member.password)
    expect(elsewhere.locator("h1")).to_have_text("Profile")

    # `page` stays signed in while the reset is done from a third browser
    third = elsewhere.context.browser.new_context().new_page()
    third.goto(base_url + "/accounts/password/reset/")
    third.fill("#id_email", member.email)
    submit(third)
    new_password = "a reset passphrase of length 7"
    third.goto(mail.link(member.email, r"http://\S+/accounts/password/reset/key/\S+"))
    third.fill("#id_password1", new_password)
    third.fill("#id_password2", new_password)
    submit(third)
    third.context.close()

    for browser_page in (page, elsewhere):
        browser_page.goto(base_url + "/")
        expect(browser_page).to_have_url(re.compile(r"/accounts/login/"))
    subject, _ = mail.latest(member.email, subject="Password Reset")
    sign_in(page, base_url, member.username, new_password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_back_after_signing_out_shows_nothing_of_the_account(page: Page, base_url, member):
    """ENT-22"""
    page.goto(base_url + "/accounts/email/")
    expect(page.locator("main")).to_contain_text(member.email)
    sign_out(page, base_url)
    for _ in range(2):  # back past the sign-out page, to where the account pages were
        page.go_back()
        expect(page.locator("body")).not_to_contain_text(member.email)
        expect(page.locator("nav.side")).to_have_count(0)


def test_sign_in_ignores_capitals_and_stray_spaces(page: Page, base_url, member):
    """ENT-23"""
    for login in (member.username.upper(), f"  {member.email.upper()}  ", f" {member.username} "):
        sign_out(page, base_url)
        sign_in(page, base_url, login, member.password)
        expect(page.locator("h1")).to_have_text("Profile")
