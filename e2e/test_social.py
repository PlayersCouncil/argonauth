import re

from playwright.sync_api import Page, expect

from .conftest import (
    PASSWORD, confirm_dialog, dummy_sign_in, new_uid, reenter_password, sign_in, sign_out, sign_up, submit,
)

CONNECT = re.compile(r"/accounts/connect-existing/")


def provider_button(page: Page):
    return page.locator("button[data-provider=dummy]")


def test_sign_up_through_a_provider_lands_on_our_form(page: Page, base_url, person, mail):
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()  # straight to the provider: no "continue?" page
    dummy_sign_in(page, new_uid(), person.email)
    expect(page.locator("h1")).to_have_text("Register")
    expect(page.locator("#id_email")).to_have_value(person.email)
    page.fill("#id_username", person.username)
    page.fill("#id_display_name", person.display_name)
    submit(page)
    # The provider vouched for the address, so there is nothing to verify
    expect(page.locator("h1")).to_have_text("Profile")
    expect(page.locator(".top-user")).to_have_text(person.display_name)


def test_a_provider_made_account_can_set_a_password_and_use_it(page: Page, base_url, person, mail):
    uid = new_uid()
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()
    dummy_sign_in(page, uid, person.email)
    page.fill("#id_username", person.username)
    page.fill("#id_display_name", person.display_name)
    submit(page)
    page.goto(base_url + "/accounts/password/change/")
    # No password to re-enter, so the check is a code sent to the account's address
    expect(page).to_have_url(re.compile(r"/accounts/reauthenticate/code/"))
    submit(page)  # "Request Code"
    _, text = mail.latest(person.email, "code")
    page.fill("#id_code", re.search(r"^\s*([A-Z0-9-]{4,})\s*$", text, re.M).group(1))
    submit(page)
    expect(page).to_have_url(re.compile(r"/accounts/password/set/"))
    page.fill("#id_password1", PASSWORD)
    page.fill("#id_password2", PASSWORD)
    submit(page)
    sign_out(page, base_url)
    sign_in(page, base_url, person.username, PASSWORD)
    expect(page.locator("h1")).to_have_text("Profile")


def test_connect_then_sign_in_with_it_then_disconnect(page: Page, base_url, member, mail):
    uid = new_uid()
    page.get_by_role("link", name="Connected Logins").click()
    expect(page.locator("h1")).to_have_text("Connected Logins")
    expect(page.locator("main h2")).to_have_text("Add Third Party Login")
    expect(page.locator("main")).to_contain_text("we do not access information on these accounts")
    provider_button(page).click()
    dummy_sign_in(page, uid, "whatever_" + member.email)
    reenter_password(page)  # connecting a login is a sensitive change
    rows = page.locator("table.rows tbody tr")
    expect(rows).to_have_count(1)
    expect(rows.first).to_contain_text("Dummy")
    mail.latest(member.email, "Third-Party Account Connected")

    # It now signs in to the same account
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()
    dummy_sign_in(page, uid, "whatever_" + member.email)
    expect(page.locator(".top-user")).to_have_text(member.display_name)

    # Removing asks first, in the site's own dialog
    page.goto(base_url + "/accounts/3rdparty/")
    rows.first.get_by_role("button", name="Remove").click()
    expect(page.locator("#confirm-message")).to_contain_text("Remove Dummy?")
    confirm_dialog(page, accept=False)
    expect(rows).to_have_count(1)
    rows.first.get_by_role("button", name="Remove").click()
    confirm_dialog(page)
    reenter_password(page)
    expect(rows).to_have_count(0)
    mail.latest(member.email, "Third-Party Account Disconnected")


def test_the_only_way_in_cannot_be_removed(page: Page, base_url, person):
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()
    dummy_sign_in(page, new_uid(), person.email)
    page.fill("#id_username", person.username)
    page.fill("#id_display_name", person.display_name)
    submit(page)
    page.goto(base_url + "/accounts/3rdparty/")
    page.locator("table.rows").get_by_role("button", name="Remove").click()
    confirm_dialog(page)
    expect(page.locator(".errorlist")).to_be_visible()
    expect(page.locator("table.rows tbody tr")).to_have_count(1)


# --- "You already have an account" ------------------------------------------------

def arrive_with_matching_email(page: Page, base_url, member, uid=None):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()
    dummy_sign_in(page, uid or new_uid(), member.email)
    expect(page).to_have_url(CONNECT)
    expect(page.locator("h1")).to_have_text("You Already Have An Account")
    expect(page.locator("main")).to_contain_text(member.email)


def test_matching_email_is_not_signed_in_and_wrong_password_connects_nothing(page: Page, base_url, member):
    arrive_with_matching_email(page, base_url, member)
    page.fill("#id_pw-password", "not the password at all")
    page.locator("#connect-password-form button[type=submit]").click()
    expect(page.locator("#connect-password-form .errorlist")).to_be_visible()
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))


def test_matching_email_and_the_right_password_connects(page: Page, base_url, member, mail):
    uid = new_uid()
    arrive_with_matching_email(page, base_url, member, uid)
    page.fill("#id_pw-password", member.password)
    page.locator("#connect-password-form button[type=submit]").click()
    expect(page.locator(".messages")).to_contain_text("Dummy is now connected to your account.")
    expect(page.locator(".top-user")).to_have_text(member.display_name)
    mail.latest(member.email, "Third-Party Account Connected")

    # Next time the provider goes straight in
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()
    dummy_sign_in(page, uid, member.email)
    expect(page.locator("h1")).to_have_text("Profile")


def test_matching_email_and_an_emailed_code_connects(page: Page, base_url, member, mail):
    arrive_with_matching_email(page, base_url, member)
    page.get_by_role("button", name="Email me a code instead").click()
    expect(page.locator(".messages")).to_contain_text(member.email)
    _, text = mail.latest(member.email, "code to connect")
    code = re.search(r"\b\d{6}\b", text).group(0)

    page.fill("#id_code-code", "000000" if code != "000000" else "111111")
    page.locator("#connect-code-form button").click()
    expect(page.locator("#connect-code-form .errorlist")).to_be_visible()

    page.fill("#id_code-code", code)
    page.locator("#connect-code-form button").click()
    expect(page.locator(".messages")).to_contain_text("Dummy is now connected")
    page.goto(base_url + "/accounts/3rdparty/")
    expect(page.locator("table.rows tbody tr")).to_have_count(1)


def test_cancel_connects_nothing(page: Page, base_url, member):
    arrive_with_matching_email(page, base_url, member)
    page.get_by_role("button", name="Cancel, and don't connect anything").click()
    expect(page).to_have_url(re.compile(r"/accounts/login/"))
    sign_in(page, base_url, member.username, member.password)
    page.goto(base_url + "/accounts/3rdparty/")
    expect(page.locator("table.rows tbody tr")).to_have_count(0)


def test_an_address_the_provider_does_not_vouch_for_gets_the_ordinary_sign_up_form(page: Page, base_url, member):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    provider_button(page).click()
    dummy_sign_in(page, new_uid(), member.email, verified=False)
    expect(page).not_to_have_url(CONNECT)
    expect(page.locator("h1")).to_have_text("Register")
    expect(page.locator("main")).not_to_contain_text("already")


def test_a_provider_login_already_on_another_account_cannot_be_connected(page: Page, base_url, member, elsewhere, person, mail):
    """SOC-10"""
    uid = new_uid()
    # `member` connects it first
    page.goto(base_url + "/accounts/3rdparty/")
    provider_button(page).click()
    dummy_sign_in(page, uid, "shared_" + member.email)
    reenter_password(page)
    expect(page.locator("table.rows tbody tr")).to_have_count(1)

    # Someone else, signed in to their own account, tries the same provider login
    other = type(person)()
    sign_up(elsewhere, base_url, other, mail)
    sign_in(elsewhere, base_url, other.username, other.password)
    elsewhere.goto(base_url + "/accounts/3rdparty/")
    provider_button(elsewhere).click()
    dummy_sign_in(elsewhere, uid, "shared_" + member.email)
    reenter_password(elsewhere, other.password)
    expect(elsewhere.locator(".messages")).to_contain_text("already connected to a different account")
    expect(elsewhere.locator(".top-user")).to_have_text(other.display_name)  # still themselves
    expect(elsewhere.locator("table.rows tbody tr")).to_have_count(0)

    # The first account still has it, and it still signs that account in
    page.reload()
    expect(page.locator("table.rows tbody tr")).to_have_count(1)
    sign_out(page, base_url)
    provider_button(page).click()
    dummy_sign_in(page, uid, "shared_" + member.email)
    expect(page.locator(".top-user")).to_have_text(member.display_name)
