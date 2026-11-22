import re
import time

from playwright.sync_api import Page, expect

from .conftest import PASSWORD, sign_in, sign_out, sign_up, submit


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
    expect(page.locator("h1")).to_contain_text("Verify")
    assert mail.count(person.email) == 0


def test_reset_password(page: Page, base_url, member, mail):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    page.get_by_role("link", name="Forgot your password?").click()
    page.fill("#id_email", member.email)
    submit(page)
    page.goto(mail.link(member.email, r"http://\S+/accounts/password/reset/key/\S+", subject="Password Reset Email"))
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
    expect(page.locator(".lang button")).to_be_hidden()  # choosing is the action; there is no Change button
    page.select_option("#lang-select", "fr")
    expect(page.locator("html")).to_have_attribute("lang", "fr")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    expect(page.locator("main label[for=id_password]")).to_have_text("Mot de passe")
