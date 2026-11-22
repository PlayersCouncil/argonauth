"""Every page: in our layout, usable at phone width, nothing overflowing, no script errors
(the console check is in conftest.py and applies to every test in the suite)."""
import pytest
from playwright.sync_api import Page, expect

from .conftest import reenter_password, sign_out

SIGNED_OUT = ["/accounts/login/", "/accounts/signup/", "/accounts/password/reset/", "/privacy/", "/no/such/page"]
SIGNED_IN = [
    "/", "/accounts/email/", "/accounts/password/change/", "/accounts/3rdparty/", "/accounts/2fa/",
    "/accounts/2fa/totp/activate/", "/accounts/sessions/", "/linked/", "/username/", "/accounts/logout/", "/privacy/",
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


def test_header_and_footer_stay_put_and_only_the_page_scrolls(page: Page, base_url):
    """Ketura, 2026-11-22: everything is one page; registration is the long one."""
    page.set_viewport_size({"width": 1920, "height": 700})  # short enough that the form cannot fit
    page.goto(base_url + "/accounts/signup/")
    assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight"), "the window itself scrolls"
    body = page.locator(".gate-body")
    assert body.evaluate("el => el.scrollHeight > el.clientHeight"), "nothing to scroll: make the viewport shorter"
    body.evaluate("el => el.scrollTo(0, el.scrollHeight)")
    expect(page.locator("header.top")).to_be_in_viewport(ratio=1)
    expect(page.locator("footer.foot")).to_be_in_viewport(ratio=1)
    expect(page.locator("nav.tabs")).to_be_in_viewport(ratio=1)
    expect(page.locator("main form button[type=submit]").first).to_be_in_viewport()


def test_header_and_footer_contents_keep_to_the_width_of_the_site(page: Page, base_url, member):
    page.set_viewport_size({"width": 1920, "height": 1080})
    site = page.locator(".manage").bounding_box()
    for selector in (".top .brand", ".top a[href$='/accounts/logout/']", ".foot a"):
        box = page.locator(selector).bounding_box()
        assert site["x"] <= box["x"] and box["x"] + box["width"] <= site["x"] + site["width"], selector
    assert site["x"] > 300  # the gutters either side are real


def test_the_four_surfaces_are_four_different_colours(page: Page, base_url, member):
    def bg(selector):
        return page.locator(selector).evaluate("el => getComputedStyle(el).backgroundColor")

    colours = [bg("body"), bg("header.top"), bg("main.content"), bg("nav.side")]
    assert colours[0] == "rgb(0, 0, 0)" and len(set(colours)) == 4, colours
    assert bg("footer.foot") == colours[1]
    brightness = [sum(int(n) for n in c[4:-1].split(",")) for c in colours]
    assert brightness == sorted(brightness), colours  # gutter < header/footer < page < menu


def test_nothing_animates_as_a_page_loads(page: Page, base_url, member):
    durations = page.evaluate(
        """() => [...document.querySelectorAll("*")].map(el => getComputedStyle(el))
              .filter(s => s.transitionDuration !== "0s" || s.animationName !== "none").length"""
    )
    assert durations == 0
