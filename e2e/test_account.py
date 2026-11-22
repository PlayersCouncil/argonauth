import re

from playwright.sync_api import Page, expect

from .conftest import PASSWORD, SEED_PASSWORD, confirm_dialog, reenter_password, sign_in, sign_out, submit, totp


def test_profile_changes_the_display_name_and_shows_the_username_without_letting_it_change(page: Page, base_url, member):
    expect(page.locator("#id_username")).to_be_disabled()
    expect(page.locator("#id_username")).to_have_value(member.username)
    expect(page.locator("main")).not_to_contain_text("Account ID")
    page.fill("#id_display_name", "Mr. Underhill")
    submit(page)
    expect(page.locator(".messages")).to_contain_text("Profile saved.")
    expect(page.locator(".top-user")).to_have_text("Mr. Underhill")
    expect(page.locator("#id_username")).to_have_value(member.username)


def test_profile_language_changes_the_pages_and_sticks(page: Page, base_url, member):
    page.select_option("#id_language", "cs")
    submit(page)
    expect(page.locator("html")).to_have_attribute("lang", "cs")
    page.goto(base_url + "/accounts/email/")
    expect(page.locator("h1")).to_have_text("E-mailové adresy")
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("html")).to_have_attribute("lang", "cs")


def email_row(page: Page, address):
    return page.locator(f'table.rows tbody tr[data-email="{address}"]')


def test_add_verify_promote_and_remove_an_email_address(page: Page, base_url, member, mail):
    second = "second_" + member.email
    page.goto(base_url + "/accounts/email/")
    # The primary address has nothing to press: it cannot be removed, re-verified or re-promoted
    expect(email_row(page, member.email).locator("button")).to_have_count(0)

    page.fill("#id_email", second)
    page.get_by_role("button", name="Add Email").click()
    reenter_password(page)
    row = email_row(page, second)
    expect(row.locator(".badge.unverified")).to_be_visible()
    expect(row.locator("button")).to_have_text(["Re-send Verification", "Remove"])

    page.goto(mail.link(second, r"http://\S+/accounts/confirm-email/\S+"))
    submit(page)
    page.goto(base_url + "/accounts/email/")
    row = email_row(page, second)
    expect(row.locator("button")).to_have_text(["Make Primary", "Remove"])  # verified: nothing to re-send

    row.get_by_role("button", name="Make Primary").click()
    reenter_password(page)
    expect(email_row(page, second).locator(".badge.primary")).to_be_visible()
    expect(email_row(page, second).locator("button")).to_have_count(0)
    mail.latest(member.email, "Email Changed")  # security email to the old primary

    # The old address can now go: asked in the site's own dialog, and "Cancel" means no
    old = email_row(page, member.email)
    old.get_by_role("button", name="Remove").click()
    expect(page.locator("#confirm-message")).to_have_text(f"Remove {member.email} from your account?")
    confirm_dialog(page, accept=False)
    expect(email_row(page, member.email)).to_have_count(1)
    old.get_by_role("button", name="Remove").click()
    confirm_dialog(page)
    reenter_password(page)
    expect(email_row(page, member.email)).to_have_count(0)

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


def test_pc_accounts_for_someone_with_none(page: Page, base_url, member):
    menu = page.locator("nav.side a")
    expect(menu).to_have_text(
        ["Profile", "PC Accounts", "Email Addresses", "Password", "Connected Logins", "Two-Factor Authentication", "Sessions"]
    )
    menu.nth(1).click()
    expect(page.locator("h1")).to_have_text("PC Accounts")
    expect(page.locator(".system h2")).to_have_text(
        ["GEMP", "LOTR-TCG Wiki", "Red Book", "The Last Homely House", "CobraCards"]
    )
    expect(page.locator(".system[data-system=gemp]")).to_contain_text("None linked.")
    redbook = page.locator(".system[data-system=redbook]")
    expect(redbook.get_by_role("link", name="on RedBook")).to_have_attribute("href", "https://redbook.lotrtcgpc.net")
    expect(redbook.locator("button")).to_have_count(0)


def test_pc_accounts_for_a_seeded_person(page: Page, base_url):
    sign_in(page, base_url, "frodo", SEED_PASSWORD)
    page.goto(base_url + "/linked/")
    gemp = page.locator(".system[data-system=gemp]")
    expect(gemp.locator("tbody tr")).to_have_count(2)
    expect(gemp.locator("tbody")).to_contain_text("Frodo")
    expect(gemp.locator("tbody")).to_contain_text("Underhill")
    expect(gemp.locator(".badge.primary")).to_have_count(1)
    expect(gemp).to_contain_text("Created with this account")
    expect(page.locator(".system[data-system=tlhh] tbody")).to_contain_text("frodo_b")
    expect(page.locator(".system[data-system=cc] tbody")).to_contain_text("FrodoOfTheShire")
    # The button sits centred under its table
    button = gemp.get_by_role("button", name="Link Account")
    box, table = button.bounding_box(), gemp.locator("table").bounding_box()
    assert box["y"] > table["y"] + table["height"]
    # Nothing here removes a link
    expect(page.locator("main form")).to_have_count(0)
