"""The admin: reached only through the ordinary sign-in and its two-factor step,
and working under the strict Content-Security-Policy (the console check in
conftest.py fails a test on any blocked script or style)."""
import re
import time

from playwright.sync_api import Page, expect

from .conftest import SEED_PASSWORD, new_uid, sign_in, submit, totp

DEV_ADMIN_TOTP_SECRET = "ARGONAUTHDEVADMINSECRETAAAAAAAAA"  # links/management/commands/seed_dev.py


_used = set()


def unused_code():
    """A code is accepted once. Two sign-ins inside the same 30 seconds need two codes, so wait for the next."""
    while int(time.time() // 30) in _used:
        time.sleep(0.5)
    _used.add(int(time.time() // 30))
    return totp(DEV_ADMIN_TOTP_SECRET)


def admin_sign_in(page: Page, base_url):
    page.goto(base_url + "/admin/")
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))  # ours, not Django's admin form
    page.fill("#id_login", "admin")
    page.fill("#id_password", SEED_PASSWORD)
    submit(page)
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))
    page.fill("#id_code", unused_code())
    submit(page)
    if "/accounts/2fa/authenticate/" in page.url:
        # That code was spent by an earlier run of this suite inside the same 30 seconds
        page.fill("#id_code", unused_code())
        submit(page)
    expect(page).to_have_url(base_url + "/admin/")


def test_admin_needs_the_second_step_and_then_works(page: Page, base_url):
    admin_sign_in(page, base_url)
    # Back on the account pages, staff have a way in beside their name
    page.goto(base_url + "/")
    expect(page.locator(".who")).to_have_text(re.compile(r"Mod Queue.*·\s*Admin Dashboard\s*·\s*Admin", re.S))
    page.get_by_role("link", name="Admin Dashboard").click()
    expect(page).to_have_url(base_url + "/admin/")
    for path in ("accounts/user/", "links/link/", "links/linkevent/", "accounts/reservedname/", "allauth_idp_oidc/client/"):
        page.goto(f"{base_url}/admin/{path}")
        expect(page.locator("#content h1")).to_be_visible()
    page.goto(base_url + "/admin/accounts/user/?q=frodo")
    expect(page.locator("#result_list")).to_contain_text("frodo@example.com")


def test_a_member_cannot_open_the_admin(page: Page, base_url, member):
    response = page.goto(base_url + "/admin/")
    assert response.status == 403


def test_admin_links_and_unlinks_with_a_reason(page: Page, base_url):
    admin_sign_in(page, base_url)
    external_id = str(new_uid())
    page.goto(base_url + "/admin/links/link/add/")
    # The person is picked by search (autocomplete); fill the underlying field directly
    page.locator(".select2-selection").click()
    page.locator(".select2-search__field").fill("pippin")
    page.locator(".select2-results__option", has_text="pippin").click()
    page.select_option("#id_system", "gemp")
    page.fill("#id_external_id", external_id)
    page.fill("#id_external_name", "Fool of a Took")
    page.locator("input[name=_save]").click()
    row = page.locator("#result_list tr", has_text=external_id)
    expect(row).to_contain_text("admin:admin")

    row.locator("th a, td a").first.click()
    page.get_by_role("link", name="Delete").click()
    page.locator("input[type=submit]").click()  # no reason given
    expect(page.locator("#unlink-reason")).to_be_visible()  # the browser itself insists
    page.fill("#unlink-reason", "Browser test: linked on purpose, removed on purpose")
    page.locator("input[type=submit]").click()
    expect(page.locator("#result_list")).not_to_contain_text(external_id)

    page.goto(base_url + "/admin/links/linkevent/?action__exact=admin")
    expect(page.locator("#result_list")).to_contain_text("Browser test: linked on purpose")


def test_a_reserved_name_is_refused_at_sign_up_with_the_reason(page: Page, base_url, person):
    page.goto(base_url + "/accounts/signup/")
    page.fill("#id_username", "Moderator")
    page.fill("#id_email", person.email)
    page.fill("#id_display_name", person.display_name)
    page.fill("#id_password1", person.password)
    page.fill("#id_password2", person.password)
    time.sleep(2.2)
    submit(page)
    expect(page.locator(".field.has-error")).to_contain_text("That username is reserved.")
