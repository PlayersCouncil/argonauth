"""The admin: reached only through the ordinary sign-in and its two-factor step,
and working under the strict Content-Security-Policy (the console check in
conftest.py fails a test on any blocked script or style)."""
import re
import time

import pytest
from playwright.sync_api import Page, expect

from .conftest import admin_find_user, admin_sign_in, enable_two_factor, new_uid, sign_in, sign_out, submit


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
    page.fill("#id_reason", "Browser test: named three of the account's decks")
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


# --- Second round of cases (the test-case sheet, ADM-04 onwards, and the admin's look) -------

def admin_add_link(admin_page: Page, base_url, username, external_id, name):
    admin_page.goto(base_url + "/admin/links/link/add/")
    admin_page.locator(".select2-selection").click()
    admin_page.locator(".select2-search__field").fill(username)
    admin_page.locator(".select2-results__option", has_text=username).click()
    admin_page.select_option("#id_system", "gemp")
    admin_page.fill("#id_external_id", external_id)
    admin_page.fill("#id_external_name", name)
    admin_page.fill("#id_reason", "Browser test")
    admin_page.locator("input[name=_save]").click()
    expect(admin_page.locator("#result_list tr", has_text=external_id)).to_be_visible()


def set_active(admin_page: Page, base_url, username, active):
    admin_find_user(admin_page, base_url, username)
    admin_page.set_checked("#id_is_active", active)
    admin_page.locator("input[name=_save]").click()
    expect(admin_page.locator(".messagelist .success")).to_be_visible()


def test_only_staff_see_the_admin_and_queue_links(page: Page, base_url, member, admin_page):
    """ADM-04"""
    expect(page.locator(".top-user")).to_have_text(member.display_name)
    for name in ("Admin Dashboard", "Mod Queue", "Main Site"):
        expect(page.get_by_role("link", name=name)).to_have_count(0)
    admin_page.goto(base_url + "/")
    expect(admin_page.locator(".who").get_by_role("link", name="Admin Dashboard")).to_be_visible()
    expect(admin_page.locator(".who").get_by_role("link", name="Mod Queue")).to_be_visible()


def test_disabling_an_account_ends_its_sessions_and_enabling_restores_it(page: Page, base_url, member, admin_page):
    """ADM-05, ADM-06 and ENT-16"""
    external_id = str(new_uid())
    admin_add_link(admin_page, base_url, member.username, external_id, "Kept Through It")
    page.goto(base_url + "/linked/")
    expect(page.locator(".system[data-system=gemp]")).to_contain_text("Kept Through It")

    set_active(admin_page, base_url, member.username, False)
    # Recorded with who did it, in the admin's history and in the account log
    admin_find_user(admin_page, base_url, member.username)
    admin_page.get_by_role("link", name="History").click()
    row = admin_page.locator("#change-history tbody tr").last
    expect(row).to_contain_text("admin")
    expect(row).to_contain_text("Changed Active")
    admin_page.go_back()
    admin_page.get_by_role("link", name="Account Log").click()
    expect(admin_page.locator("#result_list")).to_contain_text("disabled")

    # The person's next click anywhere lands on sign-in...
    page.locator("nav.side").get_by_role("link", name="Email Addresses").click()
    expect(page).to_have_url(re.compile(r"/accounts/login/\?next="))
    # ...and the right password no longer gets in. The page says the account is disabled,
    # and only says so to someone who has the password: a wrong one gets the usual error.
    sign_in(page, base_url, member.username, "not the password")
    expect(page.locator(".field.has-error, .errorlist").first).to_contain_text("not correct")
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("h1")).to_have_text("Account Switched Off")
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))

    set_active(admin_page, base_url, member.username, True)
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("h1")).to_have_text("Profile")
    page.goto(base_url + "/linked/")
    expect(page.locator(".system[data-system=gemp]")).to_contain_text("Kept Through It")


@pytest.mark.parametrize("query", ["frodo", "FRODO@example.com", "Frodo Baggins", "Underhill", "FrodoOfTheShire"],
                         ids=["username", "email", "display-name", "gemp-name", "cobracards-name"])
def test_admin_finds_a_person(admin_page: Page, base_url, query):
    """ADM-07"""
    admin_page.goto(base_url + "/admin/accounts/user/")
    admin_page.fill("#searchbar", query)
    admin_page.locator("#changelist-search input[type=submit]").click()
    # Found, and listed once however many of their emails and links match
    expect(admin_page.locator("#result_list th.field-username", has_text=re.compile(r"^frodo$"))).to_have_count(1)


def test_admin_removes_a_lost_two_factor_with_a_reason(page: Page, base_url, member, admin_page, mail):
    """ADM-09 (Ketura, 2026-11-22: admin intervention only; there is no emailed reset)"""
    enable_two_factor(page, base_url)
    sign_out(page, base_url)
    # The person knows the password and is stuck at the second step; nothing on the page offers a way round
    # (it does say a recovery code works in the same box: that is the second factor, not a way round it)
    sign_in(page, base_url, member.username, member.password)
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))
    expect(page.locator("main")).not_to_contain_text(re.compile("email|reset", re.I))

    admin_find_user(admin_page, base_url, member.username)
    expect(admin_page.locator(".field-two_factor .readonly")).to_have_text("On")
    # What the admin checks first: the right password, and no completed sign-in after it
    admin_page.get_by_role("link", name="Account Log").click()
    expect(admin_page.locator("#result_list tbody tr").first.locator(".field-what code")).to_have_text("password_accepted")
    admin_page.go_back()

    admin_page.get_by_role("link", name="Remove Two-Factor").click()
    expect(admin_page.locator("#content")).to_contain_text("password_accepted")
    admin_page.locator("input[type=submit]").click()  # no reason
    expect(admin_page.locator("#id_reason")).to_be_visible()
    assert admin_page.locator("#id_reason:invalid").count() == 1  # the browser insists
    admin_page.fill("#id_reason", "   ")
    admin_page.locator("input[type=submit]").click()
    expect(admin_page.locator(".errorlist")).to_be_visible()  # and so does the server
    admin_page.fill("#id_reason", "Browser test: lost phone, replied from the account's address")
    admin_page.locator("input[type=submit]").click()
    expect(admin_page.locator(".messagelist .success")).to_contain_text("Two-factor authentication removed")
    expect(admin_page.locator(".field-two_factor .readonly")).to_have_text("Off")
    expect(admin_page.get_by_role("link", name="Remove Two-Factor")).to_have_count(0)

    # Recorded with who, when and why
    admin_page.get_by_role("link", name="Account Log").click()
    row = admin_page.locator("#result_list tbody tr", has_text="two_factor_removed_by_admin")
    expect(row).to_contain_text("admin removed two-factor authentication.")
    expect(row).to_contain_text("Browser test: lost phone")
    admin_page.go_back()
    admin_page.get_by_role("link", name="History").click()
    expect(admin_page.locator("#change-history")).to_contain_text("Remove Two-Factor. Reason: Browser test")

    # The person is told, signs in with the password alone, and can set it up again
    _, text = mail.latest(member.email, subject="Two-Factor Authentication Was Removed From Your Account")
    assert member.username in text
    sign_in(page, base_url, member.username, member.password)
    expect(page.locator("h1")).to_have_text("Profile")
    enable_two_factor(page, base_url)


def test_the_admin_looks_like_the_site_and_the_way_back_is_where_the_way_in_was(admin_page: Page, base_url):
    """Ketura, 2026-11-22: the admin styled like the rest of the site, with the link back to the
    main site in the same spot as the link into the admin."""
    def look(selector):
        return admin_page.locator(selector).evaluate(
            "el => { const s = getComputedStyle(el); const b = el.getBoundingClientRect();"
            " return {bg: s.backgroundColor, color: s.color, font: s.fontFamily, size: s.fontSize,"
            " x: Math.round(b.x), y: Math.round(b.y), right: Math.round(b.right), h: Math.round(b.height)}; }"
        )

    admin_page.set_viewport_size({"width": 1600, "height": 900})
    admin_page.goto(base_url + "/")
    way_in = admin_page.locator(".who").get_by_role("link", name="Admin Dashboard")
    site = {name: look(sel) for name, sel in (("top", "header.top"), ("brand", ".top .brand"), ("foot", "footer.foot"),
                                              ("user", ".top-user"), ("out", ".top a[href$='/accounts/logout/']"))}
    site["slot"] = way_in.evaluate("el => { const b = el.getBoundingClientRect(); return [Math.round(b.right), Math.round(b.y)]; }")
    site_body = look("body")["bg"]
    site_page = look("main.content")["bg"]
    way_in.click()
    expect(admin_page).to_have_url(base_url + "/admin/")

    for path in ("/admin/", "/admin/accounts/user/", "/admin/links/link/add/", "/admin/accounts/accountevent/"):
        admin_page.goto(base_url + path)
        admin = {name: look(sel) for name, sel in (("top", "header.top"), ("brand", ".top .brand"), ("foot", "footer.foot"),
                                                   ("user", ".top-user"), ("out", ".top a[href$='/accounts/logout/']"))}
        back = admin_page.locator(".who").get_by_role("link", name="Main Site")
        admin["slot"] = back.evaluate("el => { const b = el.getBoundingClientRect(); return [Math.round(b.right), Math.round(b.y)]; }")
        for name in ("top", "brand", "user", "out", "slot"):
            assert admin[name] == site[name], (path, name, admin[name], site[name])
        assert (admin["foot"]["bg"], admin["foot"]["h"], admin["foot"]["x"]) == (site["foot"]["bg"], site["foot"]["h"], site["foot"]["x"])
        assert look("body")["bg"] == site_body == "rgb(0, 0, 0)"
        assert look("#main")["bg"] == site_page
        box = admin_page.locator("#main").bounding_box()
        assert box["x"] > 200 and box["width"] < 1100  # the site's width, gutters either side
        assert admin_page.locator("#header, #user-tools, .theme-toggle").count() == 0  # none of Django's own header
        overflow = admin_page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 0, f"{path} scrolls sideways by {overflow}px"

    admin_page.locator(".who").get_by_role("link", name="Main Site").click()
    expect(admin_page).to_have_url(base_url + "/")
    expect(admin_page.locator("h1")).to_have_text("Profile")
