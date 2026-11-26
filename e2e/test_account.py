import re
import time

from playwright.sync_api import Page, expect

from .conftest import (
    SEED_PASSWORD, admin_find_user, confirm_dialog, enable_two_factor, fresh_code, reenter_password,
    sign_in, sign_out, submit, totp,
)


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
    expect(row.locator("button")).to_have_text([re.compile(r"^Send Again( \(\d+\))?$"), "Remove"])  # counts down while another cannot be sent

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
    mail.latest(member.email, "Two-Factor Authentication Was Turned On")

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
    mail.latest(member.email, "Two-Factor Authentication Was Turned Off")
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_sessions_lists_this_browser_and_signs_out_the_others(page: Page, browser, base_url, member):
    elsewhere = browser.new_context()
    other = elsewhere.new_page()
    sign_in(other, base_url, member.username, member.password)
    expect(other.locator("h1")).to_have_text("Profile")

    page.goto(base_url + "/accounts/sessions/")
    sessions, recognised = page.locator("main table.rows").nth(0), page.locator("main table.rows").nth(1)
    expect(sessions.locator("tbody tr")).to_have_count(2)
    expect(sessions.locator(".badge.current")).to_have_count(1)
    expect(sessions.locator("tbody tr").first).to_contain_text(" on ")  # "Chrome on Linux", not what the browser calls itself
    # Both browsers have signed in, so both are recognised (Decision 13: listed, and can be forgotten)
    expect(page.locator("h2#recognised")).to_have_text("Recognised Browsers")
    expect(recognised.locator("tbody tr")).to_have_count(2)
    expect(recognised.locator(".badge.current")).to_have_count(1)
    page.get_by_role("button", name="Sign Out The Other Browsers").click()
    confirm_dialog(page)
    expect(sessions.locator("tbody tr")).to_have_count(1)
    expect(page.get_by_role("button", name="Sign Out The Other Browsers")).to_have_count(0)  # nothing to press with one
    # Signing a browser out does not forget it; Forget does, and the row goes
    expect(recognised.locator("tbody tr")).to_have_count(2)
    recognised.locator("tbody tr", has_not=page.locator(".badge.current")).get_by_role("button", name="Forget").click()
    expect(page.locator("main table.rows").nth(1).locator("tbody tr")).to_have_count(1)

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
        ["GEMP", "LOTR-TCG Wiki", "RedBook", "The Last Homely House", "CobraCards"]
    )
    expect(page.locator(".system[data-system=gemp]")).to_contain_text("None linked.")
    redbook = page.locator(".system[data-system=redbook]")
    expect(redbook.get_by_role("link", name="on RedBook")).to_have_attribute("href", "http://localhost:1300/")  # docker/.env.local.example's
    expect(redbook.locator("button")).to_have_count(0)


def test_pc_accounts_for_a_seeded_person(page: Page, base_url):
    sign_in(page, base_url, "frodo", SEED_PASSWORD)
    page.goto(base_url + "/linked/")
    gemp = page.locator(".system[data-system=gemp]")
    expect(gemp.locator("tbody tr")).to_have_count(2)
    expect(gemp.locator("tbody")).to_contain_text("Frodo")
    expect(gemp.locator("tbody")).to_contain_text("Underhill")
    expect(gemp.locator(".badge.primary")).to_have_count(1)
    expect(gemp).to_contain_text("Created With This Account")
    expect(page.locator(".system[data-system=tlhh] tbody")).to_contain_text("frodo_b")
    expect(page.locator(".system[data-system=cc] tbody")).to_contain_text("FrodoOfTheShire")
    # The button sits centred under its table
    button = gemp.get_by_role("button", name="Link Account")
    box, table = button.bounding_box(), gemp.locator("table").bounding_box()
    assert box["y"] > table["y"] + table["height"]
    # Nothing here removes a link
    expect(page.locator("main form")).to_have_count(0)


# --- Second round of cases (the test-case sheet, ACC-09 onwards) --------------------

MENU = [
    ("Profile", "/", "Profile"),
    ("PC Accounts", "/linked/", "PC Accounts"),
    ("Email Addresses", "/accounts/email/", "Email Addresses"),
    ("Password", "/accounts/password/change/", "Change Password"),
    ("Connected Logins", "/accounts/3rdparty/", "Connected Logins"),
    ("Two-Factor Authentication", "/accounts/2fa/", "Two-Factor Authentication"),
    ("Sessions", "/accounts/sessions/", "Sessions"),
]


def test_every_menu_page_asks_for_sign_in_and_then_returns_there(page: Page, base_url, member):
    """ACC-09"""
    for _label, path, heading in MENU:
        sign_out(page, base_url)
        page.goto(base_url + path)
        expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))
        page.fill("#id_login", member.username)
        page.fill("#id_password", member.password)
        submit(page)
        expect(page).to_have_url(base_url + path)
        expect(page.locator("h1")).to_have_text(heading)


def test_every_menu_item_opens_its_page_and_is_marked_current(page: Page, base_url, member):
    """ACC-10"""
    expect(page.locator("nav.side a")).to_have_text([label for label, _, _ in MENU])
    for label, path, heading in MENU:
        page.locator("nav.side").get_by_role("link", name=label, exact=True).click()
        expect(page).to_have_url(base_url + path)
        expect(page.locator("h1")).to_have_text(heading)
        expect(page.locator("nav.side a[aria-current=page]")).to_have_text(label)


def change_password(page: Page, base_url, old, new):
    page.goto(base_url + "/accounts/password/change/")
    page.fill("#id_oldpassword", old)
    page.fill("#id_password1", new)
    page.fill("#id_password2", new)
    submit(page)


def test_changing_the_password_signs_out_the_other_browsers(page: Page, base_url, member, mail, elsewhere):
    """ACC-11 (Ketura, 2026-11-22: a password change ends all current logins).
    The browser that made the change stays signed in."""
    sign_in(elsewhere, base_url, member.username, member.password)
    expect(elsewhere.locator("h1")).to_have_text("Profile")

    new_password = "yet another long passphrase 9"
    change_password(page, base_url, member.password, new_password)
    mail.latest(member.email, subject="Password Changed")
    elsewhere.goto(base_url + "/")
    expect(elsewhere).to_have_url(re.compile(r"/accounts/login/"))
    page.goto(base_url + "/accounts/sessions/")
    expect(page.locator("tbody tr")).to_have_count(1)
    sign_in(elsewhere, base_url, member.username, member.password)  # the old password is dead
    expect(elsewhere.locator("h1")).not_to_have_text("Profile")


def test_a_new_password_must_keep_the_rules(page: Page, base_url, member):
    """ACC-12"""
    for bad, why in (("short1", "too short"), ("password123", "too common"), (member.username, "too similar")):
        change_password(page, base_url, member.password, bad)
        expect(page.locator(".field.has-error:has(#id_password1)")).to_contain_text(why)
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)  # unchanged
    expect(page.locator("h1")).to_have_text("Profile")


def test_someone_elses_address_cannot_be_verified_and_nothing_gives_them_away(page: Page, base_url, member, mail, elsewhere):
    """ACC-13: frodo@example.com is a seeded account's verified address."""
    before = mail.count("frodo@example.com")
    page.goto(base_url + "/accounts/email/")
    page.fill("#id_email", "frodo@example.com")
    page.get_by_role("button", name="Add Email").click()
    reenter_password(page)
    # To the person adding it, it looks like any other address: listed, unverified, an email on its way
    row = email_row(page, "frodo@example.com")
    expect(row.locator(".badge.unverified")).to_be_visible()
    expect(row.get_by_role("button", name="Make Primary")).to_have_count(0)
    expect(page.locator("main")).not_to_contain_text(re.compile("already|in use|taken|another account", re.I))

    # The email goes to the address's real owner. Following it verifies nothing.
    mail.wait_for_count("frodo@example.com", before + 1)
    elsewhere.goto(mail.link("frodo@example.com", r"http://\S+/accounts/confirm-email/\S+"))
    expect(elsewhere.locator("main")).to_contain_text("that address is already confirmed on a PC account")
    expect(elsewhere.locator("main form button[type=submit]")).to_have_count(0)
    page.goto(base_url + "/accounts/email/")
    expect(email_row(page, "frodo@example.com").locator(".badge.unverified")).to_be_visible()

    # Nor does it sign in to this account, and frodo's own sign-in is untouched
    sign_out(page, base_url)
    sign_in(page, base_url, "frodo@example.com", member.password)
    expect(page.locator("h1")).not_to_have_text("Profile")
    sign_in(page, base_url, "frodo@example.com", SEED_PASSWORD)
    expect(page.locator(".top-user")).to_have_text("Frodo Baggins")


def test_a_reset_goes_to_the_new_primary_address(page: Page, base_url, member, mail):
    """ACC-14"""
    second = member.email.replace("e2e_", "alt_")  # not containing the first: Mailpit's search matches parts
    page.goto(base_url + "/accounts/email/")
    page.fill("#id_email", second)
    page.get_by_role("button", name="Add Email").click()
    reenter_password(page)
    page.goto(mail.link(second, r"http://\S+/accounts/confirm-email/\S+"))
    submit(page)
    page.goto(base_url + "/accounts/email/")
    email_row(page, second).get_by_role("button", name="Make Primary").click()
    reenter_password(page)
    expect(email_row(page, second).locator(".badge.primary")).to_be_visible()
    sign_out(page, base_url)

    old_count = mail.count(member.email)
    page.goto(base_url + "/accounts/password/reset/")
    page.fill("#id_email", second)
    submit(page)
    link = mail.link(second, r"http://\S+/accounts/password/reset/key/\S+", subject="Reset Your Password")
    assert mail.count(member.email) == old_count  # nothing to the old address
    new_password = "a reset passphrase of length 7"
    page.goto(link)
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)
    sign_in(page, base_url, second, new_password)
    expect(page.locator("h1")).to_have_text("Profile")


def test_wrong_two_factor_codes_lock_the_sign_in(page: Page, base_url, member):
    """ACC-15"""
    secret, _ = enable_two_factor(page, base_url)
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))
    for _ in range(5):
        page.fill("#id_code", "000000")
        submit(page)
        expect(page.locator(".errorlist")).to_be_visible()
    started = time.time()
    page.fill("#id_code", fresh_code(secret, set()))  # the right code now waits too
    submit(page)
    expect(page.locator("main")).to_contain_text("Too many")
    assert time.time() - started < 20, "the lock had lapsed before it was tested"
    page.goto(base_url + "/")
    expect(page).not_to_have_url(base_url + "/")  # still not in


def test_recovery_codes_show_how_many_are_left_and_can_be_replaced(page: Page, base_url, member):
    """ADM-10 and ACC-16"""
    secret, codes = enable_two_factor(page, base_url)
    page.goto(base_url + "/accounts/2fa/")
    expect(page.locator("main")).to_contain_text("10 of your 10 recovery codes are still unused.")

    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    page.fill("#id_code", codes[0])
    submit(page)
    expect(page.locator("h1")).to_have_text("Profile")
    page.goto(base_url + "/accounts/2fa/")
    expect(page.locator("main")).to_contain_text("9 of your 10 recovery codes are still unused.")

    page.get_by_role("link", name="Generate").click()
    reenter_password(page)
    submit(page)
    new_codes = page.locator("#recovery_codes").input_value().split()
    assert len(new_codes) == 10 and not set(new_codes) & set(codes)
    page.goto(base_url + "/accounts/2fa/")
    expect(page.locator("main")).to_contain_text("10 of your 10 recovery codes are still unused.")

    # A spent code and a replaced code are both refused; a new one works
    sign_out(page, base_url)
    sign_in(page, base_url, member.username, member.password)
    for dead in (codes[0], codes[1]):
        page.fill("#id_code", dead)
        submit(page)
        expect(page.locator(".errorlist")).to_be_visible()
    page.fill("#id_code", new_codes[0])
    submit(page)
    expect(page.locator("h1")).to_have_text("Profile")


def test_staff_who_remove_their_two_factor_are_sent_to_switch_it_back_on(page: Page, base_url, member, admin_page):
    """ACC-17"""
    admin_find_user(admin_page, base_url, member.username)
    admin_page.check("#id_is_staff")
    admin_page.check("#id_is_superuser")
    admin_page.locator("input[name=_save]").click()
    expect(admin_page.locator(".messagelist .success")).to_be_visible()

    # Staff now, but not into the admin or the queue without two-factor
    for path in ("/admin/", "/moderation/"):
        page.goto(base_url + path)
        expect(page).to_have_url(base_url + "/accounts/2fa/")
    secret, _ = enable_two_factor(page, base_url)
    # This browser signed in before the account had two-factor: it is asked for a code
    # once before its first staff page (audit R-17), and then carries on to that page
    page.goto(base_url + "/admin/")
    expect(page).to_have_url(base_url + "/accounts/2fa/reauthenticate/?next=%2Fadmin%2F")
    page.fill("#id_code", fresh_code(secret, {int(time.time() // 30)}))
    submit(page)
    expect(page.locator("#content h1")).to_have_text("Admin Dashboard")
    page.goto(base_url + "/moderation/")
    expect(page).to_have_url(base_url + "/moderation/")

    page.goto(base_url + "/accounts/2fa/")
    page.get_by_role("link", name="Deactivate").click()
    reenter_password(page)
    submit(page)
    for path in ("/admin/", "/moderation/"):
        page.goto(base_url + path)
        expect(page).to_have_url(base_url + "/accounts/2fa/")
    expect(page.locator(".messages")).to_contain_text("two-factor")

    # Leave no extra admin behind
    admin_find_user(admin_page, base_url, member.username)
    admin_page.uncheck("#id_is_staff")
    admin_page.uncheck("#id_is_superuser")
    admin_page.locator("input[name=_save]").click()


def test_a_password_reset_does_not_get_round_two_factor(page: Page, base_url, member, mail):
    """ACC-18"""
    secret, _ = enable_two_factor(page, base_url)
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/password/reset/")
    page.fill("#id_email", member.email)
    submit(page)
    new_password = "a reset passphrase of length 7"
    page.goto(mail.link(member.email, r"http://\S+/accounts/password/reset/key/\S+"))
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))  # the reset itself signs nobody in

    sign_in(page, base_url, member.username, new_password)
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))  # the password alone is not enough
    page.fill("#id_code", totp(secret))
    submit(page)
    expect(page.locator("h1")).to_have_text("Profile")
