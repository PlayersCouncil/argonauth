"""Every page: in our layout, usable at phone width, nothing overflowing, no script errors
(the console check is in conftest.py and applies to every test in the suite)."""
import pytest
from playwright.sync_api import Page, expect

from .conftest import reenter_password, sign_out

SIGNED_OUT = ["/accounts/login/", "/accounts/signup/", "/accounts/password/reset/", "/privacy/", "/no/such/page"]
SIGNED_IN = [
    "/", "/accounts/email/", "/accounts/password/change/", "/accounts/3rdparty/", "/accounts/2fa/",
    "/accounts/2fa/totp/activate/", "/accounts/sessions/", "/linked/", "/accounts/logout/", "/privacy/",
]
PHONE = {"width": 360, "height": 740}


def check(page: Page):
    expect(page.locator(".brand")).to_be_visible()
    expect(page.locator("h1")).to_be_visible()
    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 0, f"{page.url} scrolls sideways by {overflow}px"
    assert page.locator("script:not([src]):not([type='application/json'])").count() == 0
    assert page.locator("[style]").count() == 0, "inline style attribute"


@pytest.mark.parametrize("path", SIGNED_OUT)
@pytest.mark.parametrize("size", [None, PHONE], ids=["desktop", "phone"])
def test_signed_out_page(page: Page, base_url, path, size):
    if size:
        page.set_viewport_size(size)
    page.goto(base_url + path)
    check(page)


def test_signed_in_pages_desktop_and_phone(page: Page, base_url, member):
    for size in (None, PHONE):
        if size:
            page.set_viewport_size(size)
        for path in SIGNED_IN:
            page.goto(base_url + path)
            reenter_password(page)
            check(page)


def test_the_pillars_frame_the_form_on_a_wide_screen_and_step_aside_on_a_phone(page: Page, base_url):
    page.goto(base_url + "/accounts/login/")
    left, way, right = (page.locator(s).bounding_box() for s in (".pillar-left", ".gate-way", ".pillar-right"))
    assert left["x"] + left["width"] <= way["x"] and way["x"] + way["width"] <= right["x"]
    page.set_viewport_size(PHONE)
    expect(page.locator(".pillar-left")).to_be_hidden()
    expect(page.locator("#id_login")).to_be_visible()


def test_keyboard_only_sign_in(page: Page, base_url, member):
    sign_out(page, base_url)
    page.goto(base_url + "/accounts/login/")
    page.locator("#id_login").focus()
    page.keyboard.type(member.username)
    page.keyboard.press("Tab")
    page.keyboard.type(member.password)
    page.keyboard.press("Enter")
    expect(page.locator("h1")).to_have_text("Profile")
