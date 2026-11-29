"""The bright strip across the top of every page of a dev machine's copy of the site, so
that it is never taken for the real one (settings.DEV_BANNER; the suite itself runs with
it off, to look at the pages people will see).

How it looks is measured in a real browser (Playwright with Chrome, as in test_pass3_ux);
those tests are skipped where it is missing."""
import pytest
from django.template.loader import render_to_string
from django.test import Client as Browser

from tests.helpers import make_user
from tests.test_pages import signed_in_browser
from tests.test_pass3_ux import DESKTOP, PHONE_320, chrome, site  # noqa: F401 (fixtures)
from tests.test_settings import PROD, load

STRIP = '<div class="dev-banner" role="note" translate="no"><strong>Dev Login Only</strong>. '
SAYS = "This is not for production use."
pytestmark = pytest.mark.django_db


@pytest.fixture
def dev(settings):
    settings.DEV_BANNER = True


def _pages():
    """A page of each kind the site has: signed out, signed in, the admin, not found."""
    staff = make_user("root", "Root")
    staff.is_staff = staff.is_superuser = True
    staff.save()
    member = signed_in_browser(make_user())
    return {
        "sign-in": Browser().get("/accounts/login/"),
        "register": Browser().get("/accounts/signup/"),
        "privacy": Browser().get("/privacy/"),
        "profile": member.get("/", follow=True),
        "sessions": member.get("/accounts/sessions/", follow=True),
        "admin": signed_in_browser(staff).get("/admin/", follow=True),
        "not found": Browser().get("/no/such/page/"),
    }


def test_every_kind_of_page_of_a_dev_copy_says_so_first_thing(dev):
    for name, response in _pages().items():
        page = response.content.decode()
        assert page.count(STRIP) == 1 and SAYS in page, name
        # Before the header, so it is the first thing on the page
        assert page.index(STRIP) < page.index('<header class="top">'), name
        # Its look comes from a stylesheet of the site's own: the pages allow no inline style
        assert '<link rel="stylesheet" href="/static/dev-banner.css">' in page and "style=" not in page[page.index(STRIP) - 80:page.index(STRIP) + 250], name


def test_the_page_shown_when_something_breaks_says_so_too(dev):
    """It is rendered with nothing to go on (no request, no context), and still knows."""
    page = render_to_string("500.html")
    assert page.count(STRIP) == 1 and page.index(STRIP) < page.index('<header class="top">')


def test_nothing_of_it_is_on_any_page_otherwise():
    for name, response in _pages().items():
        page = response.content.decode()
        assert "dev-banner" not in page and "Dev Login Only" not in page, name
    assert "dev-banner" not in render_to_string("500.html")


def test_a_dev_machine_always_shows_it_and_a_server_only_when_asked():
    """A test copy on a server (dev-auth) looks exactly like the real site, so it can ask
    for the strip; the real site, which sets nothing, never shows it."""
    show = "import argonauth.settings as s; print(s.DEV_BANNER, s.LOCAL)"

    def shown(**env):
        answer = load({**PROD, **env}, show)
        assert answer.returncode == 0, answer.stderr  # a server starts with the switch set
        return answer.stdout.strip()

    assert shown() == "False False"
    assert shown(ARGONAUTH_DEV_BANNER="") == "False False"
    assert shown(ARGONAUTH_DEV_BANNER="0") == "False False"
    assert shown(ARGONAUTH_DEV_BANNER="1") == "True False"  # ...and is still a server in every other way
    local = {"ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": "http://localhost:1630"}
    assert shown(**local) == "True True"
    assert shown(**local, ARGONAUTH_DEV_BANNER="0") == "True True"  # a dev machine cannot switch it off


def test_the_switch_reaches_the_container_and_is_in_the_servers_example():
    from pathlib import Path

    docker = Path(__file__).resolve().parent.parent / "docker"
    assert "ARGONAUTH_DEV_BANNER: ${ARGONAUTH_DEV_BANNER:-}" in (docker / "docker-compose.yml").read_text()
    assert "\nARGONAUTH_DEV_BANNER=\n" in (docker / ".env.prod.example").read_text()  # empty: the real site's


@pytest.mark.parametrize("device", [DESKTOP, PHONE_320], ids=["desktop", "phone"])
@pytest.mark.parametrize("path,as_staff", [("/accounts/login/", False), ("/admin/", True)], ids=["site", "admin"])
def test_it_is_bright_yellow_across_the_whole_top_of_the_window(dev, site, device, path, as_staff):
    if as_staff:
        staff = make_user("root", "Root")
        staff.is_staff = staff.is_superuser = True
        staff.save()
    page = site(path, device, signed_in_as="root" if as_staff else None)
    strip = page.locator(".dev-banner")
    assert strip.count() == 1 and strip.is_visible()
    box, width = strip.bounding_box(), page.viewport_size["width"]
    assert box["y"] == 0 and box["x"] == 0 and abs(box["width"] - width) <= 1
    assert box["height"] <= 36  # one line, on a phone too: a strip, not a slab
    style = strip.evaluate("e => { const s = getComputedStyle(e); return [s.backgroundColor, s.color, s.textTransform] }")
    assert style == ["rgb(255, 214, 10)", "rgb(26, 20, 0)", "none"]
    # The header follows it, and nothing runs off the side
    assert page.locator("header.top").bounding_box()["y"] >= box["height"] - 1
    assert page.evaluate("document.documentElement.scrollWidth") <= width
