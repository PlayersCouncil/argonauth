"""Every page: in our layout, usable at phone width, nothing overflowing, no script errors
(the console check is in conftest.py and applies to every test in the suite)."""
import re
import urllib.parse

import pytest
from playwright.sync_api import Page, expect

from .conftest import reenter_password, sign_in, sign_out, sign_up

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


# --- Second round of cases (the test-case sheet: LAY-09, LAY-10, LAY-11) -------------

LANGUAGES = ["en", "fr", "cs", "pl", "pt-br"]
TEMPLATE_LEFTOVERS = re.compile(r"\{\{|\}\}|\{%|%\}|%\(\w+\)s|\{\w+\}|&(amp|lt|gt|quot|#\d+);")


def check_text(page: Page, language):
    expect(page.locator("html")).to_have_attribute("lang", language)
    check(page)
    text = page.locator("body").inner_text()
    found = TEMPLATE_LEFTOVERS.search(text)
    assert not found, f"{page.url} [{language}]: {text[max(0, found.start() - 40):found.end() + 40]!r}"


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_page_in_every_language(page: Page, base_url, language, person, mail):
    """LAY-09. What this can check today: each page draws in each language with the right
    `lang`, no template or placeholder text left showing, nothing overflowing, no script errors.
    What it cannot: that nothing is left in English. Only allauth's and Django's own sentences
    have translations so far; Argonauth's own are not translated yet."""
    page.goto(base_url + "/accounts/login/")
    page.select_option("#lang-select", language)
    expect(page.locator("html")).to_have_attribute("lang", language)
    for path in SIGNED_OUT:
        page.goto(base_url + path)
        check_text(page, language)

    # Registering in a language keeps it for the account
    sign_up(page, base_url, person, mail)
    sign_in(page, base_url, person.username, person.password)
    expect(page.locator("#id_language")).to_have_value(language)
    for size in (None, PHONE):
        if size:
            page.set_viewport_size(size)
        for path in SIGNED_IN:
            page.goto(base_url + path)
            reenter_password(page)
            check_text(page, language)


def test_long_names_do_not_break_the_layout(page: Page, base_url, person, mail, admin_page):
    """LAY-10: the longest username allowed and a long display name, in the widest letters."""
    person.username = ("W" * 21 + "_" + person.username[-8:])[:30]
    person.display_name = ("WWWWWWWWW " * 4).strip()
    assert len(person.username) == 30 and len(person.display_name) == 39
    sign_up(page, base_url, person, mail)
    sign_in(page, base_url, person.username, person.password)

    # Something in the queue under that name too
    page.goto(base_url + "/username/")
    wanted = ("M" * 21 + "_" + person.username[-8:])[:30]
    page.fill("#id_username", wanted)
    page.fill("#id_reason", "Browser test: a long name asking for another long name")
    page.locator("main form button[type=submit]").first.click()

    for size in ({"width": 1280, "height": 900}, PHONE):
        page.set_viewport_size(size)
        for path in ("/", "/accounts/email/", "/accounts/sessions/", "/linked/", "/username/", "/accounts/3rdparty/"):
            page.goto(base_url + path)
            check(page)
            top, user = page.locator("header.top").bounding_box(), page.locator(".top-user").bounding_box()
            assert user["x"] >= 0 and user["x"] + user["width"] <= size["width"], f"{path}: the name runs off the header"
            assert top["height"] <= 160, f"{path}: header is {top['height']}px tall"
        admin_page.set_viewport_size(size)
        for path in (f"/moderation/?q={person.username}", f"/admin/accounts/user/?q={person.username}"):
            admin_page.goto(base_url + path)
            overflow = admin_page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert overflow <= 0, f"{path} at {size['width']}px scrolls sideways by {overflow}px"
            expect(admin_page.locator("body")).to_contain_text(person.username)


def test_every_email_goes_to_the_right_person_with_links_to_this_site(page: Page, base_url, person, mail, admin_page):
    """LAY-11. Every kind of email the site sends, read in Mailpit."""
    second = person.email.replace("e2e_", "alt_")
    expected = {}  # subject (without the prefix) -> address it must have gone to

    def sent(to, subject=None, contains=""):
        full_subject, _ = mail.latest(to, contains, subject=subject)
        expected[full_subject] = to

    sign_up(page, base_url, person, mail)
    sent(person.email, "Please Confirm Your Email Address")
    sign_in(page, base_url, person.username, person.password)

    # From here the account reads Czech: allauth's emails follow it
    page.select_option("#id_language", "cs")
    page.locator("main form button[type=submit]").first.click()
    expect(page.locator("html")).to_have_attribute("lang", "cs")

    page.goto(base_url + "/accounts/email/")           # a second address: its verification
    page.fill("#id_email", second)
    page.locator("form:has(#id_email) button[type=submit]").click()
    reenter_password(page)
    mail.wait_for_count(second, 1)
    czech_subject = mail.all(second)[0]["Subject"]
    expected[czech_subject] = second
    assert czech_subject != "[Argonauth] Please Confirm Your Email Address", "the account's language was not used"

    page.goto(base_url + "/accounts/password/change/")  # password changed
    new_password = "yet another long passphrase 9"
    page.fill("#id_oldpassword", person.password)
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    page.locator("main form button[type=submit]").first.click()
    mail.wait_for_count(person.email, 2)

    page.goto(base_url + "/username/")                  # a request: to the admins; declined: to the person
    page.fill("#id_username", person.username + "_x")
    page.fill("#id_reason", "Browser test: emails")
    page.locator("main form button[type=submit]").first.click()
    sent("admin@example.com", f"Mod queue: {person.username} asks to become {person.username}_x")
    admin_page.goto(f"{base_url}/moderation/?q={person.username}")
    admin_page.locator(".queue-item", has_text=person.username).get_by_role("button", name="Decline").click()
    expect(admin_page.locator(".messages")).to_contain_text("Declined.")
    mail.wait_for_count(person.email, 3)

    sign_out(page, base_url)                             # password reset
    page.goto(base_url + "/accounts/password/reset/")
    page.fill("#id_email", person.email)
    page.locator("main form button[type=submit]").first.click()
    mail.wait_for_count(person.email, 4)

    site = urllib.parse.urlsplit(base_url).netloc
    for address in (person.email, second, "admin@example.com"):
        for message in mail.all(address):
            if address == "admin@example.com" and person.username not in message["Subject"]:
                continue  # other tests' queue emails
            subject = message["Subject"]
            assert [to["Address"] for to in message["To"]] == [address], subject
            assert not message["Cc"] and not message["Bcc"], subject
            assert subject.startswith("[Argonauth] "), subject
            assert message["HTML"] == "", f"{subject}: has an HTML part"
            links = re.findall(r"https?://[^\s>)\]]+", message["Text"])
            assert links, f"{subject}: no link at all (the footer has the site's address)"
            for link in links:
                assert urllib.parse.urlsplit(link).netloc == site, f"{subject}: links to {link}"
            assert not TEMPLATE_LEFTOVERS.search(message["Text"]), subject
    for subject, address in expected.items():
        assert any(m["Subject"] == subject for m in mail.all(address)), subject
    assert mail.count(person.email) == 4 and mail.count(second) == 1
