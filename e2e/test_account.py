import re

from playwright.sync_api import Page, expect

from .conftest import PASSWORD, SEED_PASSWORD, reenter_password, sign_in, sign_out, submit, totp


def test_profile_changes_names(page: Page, base_url, member):
    page.fill("#id_display_name", "Mr. Underhill")
    page.fill("#id_username", member.username + "_2")
    submit(page)
    expect(page.locator(".messages")).to_contain_text("Profile saved.")
    expect(page.locator(".top-user")).to_have_text("Mr. Underhill")
    account_id = page.locator("main code").inner_text()

    # The new username signs in; the ID is unchanged
    sign_out(page, base_url)
    sign_in(page, base_url, member.username + "_2", member.password)
    expect(page.locator("main code")).to_have_text(account_id)


def test_profile_refuses_a_taken_username_whatever_its_case(page: Page, base_url, member):
    page.fill("#id_username", "FRODO")  # a seeded account
    submit(page)
    expect(page.locator(".field.has-error")).to_contain_text("That username is taken.")


def test_profile_language_changes_the_pages_and_sticks(page: Page, base_url, member):
    page.select_option("#id_language", "cs")
    submit(page)
    expect(page.locator("html")).to_have_attribute("lang", "cs")
    page.goto(base_url + "/accounts/email/")
    expect(page.locator("h1")).to_have_text("E-mailové adresy")
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("html")).to_have_attribute("lang", "cs")


def test_add_verify_and_promote_an_email_address(page: Page, base_url, member, mail):
    second = "second_" + member.email
    page.goto(base_url + "/accounts/email/")
    reenter_password(page)
    page.fill("#id_email", second)
    page.get_by_role("button", name="Add Email").click()
    reenter_password(page)
    expect(page.locator("main")).to_contain_text(second)
    expect(page.locator(".badge.unverified")).to_have_count(1)

    page.goto(mail.link(second, r"http://\S+/accounts/confirm-email/\S+"))
    submit(page)
    page.goto(base_url + "/accounts/email/")
    expect(page.locator(".badge.unverified")).to_have_count(0)

    page.get_by_label(re.compile(re.escape(second))).check()
    page.get_by_role("button", name="Make Primary").click()
    reenter_password(page)
    row = page.locator(".field.choice", has_text=second)
    expect(row.locator(".badge.primary")).to_be_visible()
    # Security email to the old primary
    mail.latest(member.email, "Email Changed")

    # The new address signs in
    sign_out(page, base_url)
    sign_in(page, base_url, second, member.password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_change_password_needs_the_old_one(page: Page, base_url, member, mail):
    new_password = "yet another long passphrase 9"
    page.goto(base_url + "/accounts/password/change/")
    page.fill("#id_oldpassword", "not my password")
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)
    expect(page.locator(".field.has-error")).to_be_visible()

    page.fill("#id_oldpassword", member.password)
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)
    mail.latest(member.email, "Password Changed")
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, new_password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_two_factor_set_up_sign_in_recovery_code_and_removal(page: Page, base_url, member, mail):
    page.goto(base_url + "/accounts/2fa/")
    page.get_by_role("link", name="Activate").click()
    reenter_password(page)
    expect(page.locator("img.qr")).to_be_visible()
    secret = page.locator("#authenticator_secret").input_value()
    page.fill("#id_code", totp(secret))
    submit(page)

    # Recovery codes are shown straight away
    expect(page.locator("h1")).to_contain_text("Recovery Codes")
    codes = page.locator("#recovery_codes").input_value().split()
    assert len(codes) == 10
    mail.latest(member.email, "Authenticator App Activated")

    # Signing in now takes the second step
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))
    page.fill("#id_code", "000000")
    submit(page)
    expect(page.locator(".errorlist")).to_be_visible()
    page.fill("#id_code", totp(secret))
    submit(page)
    expect(page.locator("h1")).to_have_text("Profile")

    # A recovery code works once
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    page.fill("#id_code", codes[0])
    submit(page)
    expect(page.locator("h1")).to_have_text("Profile")
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    page.fill("#id_code", codes[0])
    submit(page)
    expect(page.locator(".errorlist")).to_be_visible()
    page.fill("#id_code", codes[1])
    submit(page)

    # Removal
    page.goto(base_url + "/accounts/2fa/")
    page.get_by_role("link", name="Deactivate").click()
    reenter_password(page)
    submit(page)
    mail.latest(member.email, "Authenticator App Deactivated")
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_sessions_lists_this_browser_and_signs_out_the_others(page: Page, browser, base_url, member):
    elsewhere = browser.new_context()
    other = elsewhere.new_page()
    sign_in(other, base_url, member.username, member.password)
    expect(other.locator("h1")).to_have_text("Profile")

    page.goto(base_url + "/accounts/sessions/")
    expect(page.locator("tbody tr")).to_have_count(2)
    expect(page.locator(".badge.current")).to_have_count(1)
    page.get_by_role("button", name="Sign Out Other Sessions").click()
    expect(page.locator("tbody tr")).to_have_count(1)

    other.goto(base_url + "/")
    expect(other).to_have_url(re.compile(r"/accounts/login/"))
    elsewhere.close()


def test_linked_accounts_for_someone_with_none(page: Page, base_url, member):
    page.get_by_role("link", name="Linked Accounts").click()
    expect(page.locator("h1")).to_have_text("Linked Accounts")
    gemp = page.locator(".system[data-system=gemp]")
    expect(gemp).to_contain_text("No Gemp account linked.")
    expect(page.locator(".system")).to_have_count(1)


def test_linked_accounts_for_a_seeded_person(page: Page, base_url):
    sign_in(page, base_url, "frodo", SEED_PASSWORD)
    page.goto(base_url + "/linked/")
    gemp = page.locator(".system[data-system=gemp]")
    expect(gemp).to_contain_text("Frodo")
    expect(gemp).to_contain_text("Underhill")
    expect(gemp.locator(".badge.primary")).to_have_count(1)
    expect(gemp).to_contain_text("created with this account")
    expect(page.locator(".system[data-system=tlhh]")).to_contain_text("frodo_b")
    expect(page.locator(".system[data-system=cc]")).to_contain_text("FrodoOfTheShire")
    # Nothing here removes a link
    expect(page.locator("main form")).to_have_count(0)
