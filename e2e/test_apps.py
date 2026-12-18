"""An app (the reference client) signing people in through Argonauth."""
import json
import re
import time
import urllib.parse

import pytest
from playwright.sync_api import Page, expect

from .conftest import (
    SEED_PASSWORD, admin_find_user, dummy_sign_in, enable_two_factor, fresh_code, new_uid, proceed, reenter_password,
    sign_in, sign_out, submit,
)


def userinfo(page: Page):
    return json.loads(page.locator("pre").last.inner_text()) if page.locator("pre").count() == 1 else json.loads(
        page.locator("h2:has-text('Who this is') + pre").inner_text()
    )


def test_app_login_from_signed_out_then_asked_whose_then_sign_out(page: Page, base_url, reference_client):
    page.goto(reference_client)
    page.get_by_role("link", name="Sign in with PC Account").click()
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/accounts/login/\?next="))
    page.fill("#id_login", "frodo")
    page.fill("#id_password", SEED_PASSWORD)
    submit(page)
    # Straight back to the app: no "allow this app?" page
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    info = userinfo(page)
    assert info["preferred_username"] == "frodo" and info["display_name"] == "Frodo Baggins"
    assert info["email_verified"] is True and len(info["sub"]) == 36
    assert {link["id"] for link in info["links"] if link["system"] == "gemp"} >= {"900001", "900002"}

    # Again, with the Argonauth session alive: asked whose sign-in this is, and Proceed goes on
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/identity/o/authorize\?"))
    expect(page.locator("h1")).to_have_text("Sign In")
    expect(page.locator("#sign-in-as")).to_have_text("Sign in to Reference Client as Frodo Baggins (frodo)?")
    expect(page.locator("main form button")).to_have_text(["Proceed", "Use A Different Account"])
    proceed(page)
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["sub"] == info["sub"]

    # The app's own renewal for the person it has (prompt=none): no page shown at all
    page.goto(reference_client + "/renew")
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["sub"] == info["sub"]

    # Sign-out from the app, which sends the ID token along: no second question, straight back
    page.goto(reference_client + "/logout")
    expect(page).to_have_url(reference_client + "/")
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))


def test_use_a_different_account_signs_that_one_out_and_the_next_to_sign_in_goes_on_to_the_app(
    page: Page, base_url, reference_client, member
):
    """Two people at one machine (Ketura, 2026-12-18): the first is still signed in to the PC
    account when the second presses the app's Sign In."""
    page.goto(reference_client + "/login")  # the member's own first trip, moments after signing in: not asked
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["preferred_username"] == member.username

    page.goto(reference_client + "/login")
    expect(page.locator("#sign-in-as")).to_have_text(
        f"Sign in to Reference Client as {member.display_name} ({member.username})?"
    )
    page.get_by_role("button", name="Use A Different Account").click()
    # Signed out of the PC account here, and at its sign-in page, still on the way to the app
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/accounts/login/\?next=%2Fidentity%2Fo%2Fauthorize"))
    expect(page.locator(".top-user")).to_have_count(0)
    expect(page.locator("main")).to_contain_text("Reference Client")
    page.fill("#id_login", "sam")
    page.fill("#id_password", SEED_PASSWORD)
    submit(page)
    # Straight on: whoever has just signed in is not asked who they are
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["preferred_username"] == "sam"
    page.goto(base_url + "/")
    expect(page.locator(".top-user")).to_have_text("Samwise")


def test_an_apps_silent_renewal_is_never_asked_and_says_when_nobody_is_signed_in(page: Page, base_url, reference_client, member):
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    sub = userinfo(page)["sub"]
    for _ in range(2):
        page.goto(reference_client + "/renew")
        expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
        assert userinfo(page)["sub"] == sub
    # Someone else signs in to the PC account in this browser: the renewal comes back as them,
    # which the app must notice (it compares `sub`)
    sign_out(page, base_url)
    sign_in(page, base_url, "sam", SEED_PASSWORD)
    page.goto(reference_client + "/renew")
    expect(page.locator("strong")).to_have_text("A different person from the one this session was for.")
    assert userinfo(page)["preferred_username"] == "sam"
    # Nobody signed in: said to the app, with nothing shown here
    sign_out(page, base_url)
    page.goto(reference_client + "/renew")
    expect(page.locator("h1")).to_have_text("Sign-in failed")
    expect(page.locator("pre")).to_contain_text("login_required")
    expect(page.get_by_role("link", name="Sign in with PC Account")).to_be_visible()


def test_app_login_survives_the_detour_through_sign_up(page: Page, base_url, reference_client, person, mail):
    """App -> sign-in page -> provider -> our sign-up form -> back at the app."""
    page.goto(reference_client + "/login")
    page.locator("button[data-provider=dummy]").click()
    dummy_sign_in(page, new_uid(), person.email)
    page.fill("#id_username", person.username)
    page.fill("#id_display_name", person.display_name)
    submit(page)
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    info = userinfo(page)
    assert info["preferred_username"] == person.username and info["links"] == []


def test_the_link_api_from_an_app(page: Page, base_url, reference_client, member):
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(r"/callback"))
    external_id = str(new_uid())
    page.fill("form[action='/link'] input[name=external_id]", external_id)
    page.fill("form[action='/link'] input[name=external_name]", "E2E " + external_id)
    page.locator("form[action='/link'] button").click()
    expect(page.locator("h2").first).to_have_text("Link API answered HTTP 201")
    assert any(link["id"] == external_id for link in userinfo(page)["links"])

    # Shown on the PC Accounts screen
    page.goto(base_url + "/linked/")
    expect(page.locator(".system[data-system=gemp]")).to_contain_text("E2E " + external_id)

    # A proof Gemp may not assert. (A new token for the same person: the app's silent renewal)
    page.goto(reference_client + "/renew")
    page.fill("form[action='/link'] input[name=external_id]", str(new_uid()))
    page.select_option("form[action='/link'] select[name=proof]", "email")
    page.locator("form[action='/link'] button").click()
    expect(page.locator("h2").first).to_have_text("Link API answered HTTP 403")


def test_an_app_request_without_pkce_is_refused_on_argonauth(page: Page, base_url):
    response = page.goto(
        base_url + "/identity/o/authorize?response_type=code&client_id=reference-client"
        "&redirect_uri=http://localhost:1632/callback&scope=openid&state=x"
    )
    assert response.status == 400
    expect(page.locator("main")).to_contain_text("PKCE")
    expect(page.locator(".brand")).to_be_visible()


# --- Second round of cases (the test-case sheet, APP-05 onwards) --------------------

def test_app_login_with_two_factor(page: Page, base_url, reference_client, member):
    """APP-05"""
    secret, _ = enable_two_factor(page, base_url)
    sign_out(page, base_url)
    page.goto(reference_client + "/login")
    page.fill("#id_login", member.username)
    page.fill("#id_password", member.password)
    submit(page)
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/accounts/2fa/authenticate/"))
    # Half-way is nowhere: not signed in until the second step is done
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/2fa/authenticate/"))
    page.fill("#id_code", fresh_code(secret, {int(time.time() // 30)}))
    submit(page)
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["preferred_username"] == member.username


def test_app_login_through_a_provider_by_someone_with_an_account(page: Page, base_url, reference_client, member):
    """APP-06"""
    uid = new_uid()
    page.goto(base_url + "/accounts/3rdparty/")
    page.locator("button[data-provider=dummy]").click()
    dummy_sign_in(page, uid, "provider_" + member.email)
    reenter_password(page)
    expect(page.locator("table.rows tbody tr")).to_have_count(1)
    sign_out(page, base_url)

    page.goto(reference_client + "/login")
    page.locator("button[data-provider=dummy]").click()
    dummy_sign_in(page, uid, "provider_" + member.email)
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    info = userinfo(page)
    assert info["preferred_username"] == member.username and info["email"] == member.email


def test_after_a_reset_the_app_is_one_click_from_the_page_you_land_on(page: Page, base_url, reference_client, member, mail):
    """APP-07 (Ketura, 2026-11-23). A reset signs nobody in and cannot know which app the person
    came from (the emailed link may be opened anywhere). So the page they land on after signing
    in offers each Council site, and one click there arrives signed in."""
    sign_out(page, base_url)
    page.goto(reference_client + "/login")
    page.get_by_role("link", name="Forgot your password?").click()
    page.fill("#id_email", member.email)
    submit(page)
    new_password = "a reset passphrase of length 7"
    page.goto(mail.link(member.email, r"http://\S+/accounts/password/reset/key/\S+"))
    page.fill("#id_password1", new_password)
    page.fill("#id_password2", new_password)
    submit(page)

    sign_in(page, base_url, member.username, new_password)
    expect(page).to_have_url(base_url + "/")
    where = page.locator("nav.where-next")
    expect(where.locator("h2")).to_have_text("You're signed in. Where to?")
    page.set_viewport_size({"width": 1280, "height": 720})
    expect(where).to_be_in_viewport(ratio=1)  # nothing to scroll for
    assert where.bounding_box()["y"] < page.locator("main h1").bounding_box()["y"]  # ahead of the page's own content
    where.get_by_role("link", name="Reference Client").click()  # locally the stand-in for a Council site
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["preferred_username"] == member.username


def test_the_page_after_sign_in_offers_each_council_site(page: Page, base_url, member):
    """APP-07: each Council site that has an address in docker/.env, as buttons, in the
    order GEMP, RedBook, the wiki, the forum. docker/.env.local.example gives the two that
    have a local address; a site with none is not shown (Decision 14: none is built in)."""
    links = page.locator("nav.where-next a.button")
    expect(links).to_have_text(["GEMP", "RedBook", "Reference Client"])
    hosts = [urllib.parse.urlsplit(links.nth(i).get_attribute("href")).netloc for i in range(2)]
    assert hosts == ["localhost:17001", "localhost:1300"]
    for size in ({"width": 1280, "height": 720}, {"width": 360, "height": 740}):
        page.set_viewport_size(size)
        for i in range(3):
            expect(links.nth(i)).to_be_in_viewport(ratio=1)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 0
    # Only there: the other account pages are not a launch pad
    page.goto(base_url + "/accounts/email/")
    expect(page.locator("nav.where-next")).to_have_count(0)


@pytest.mark.parametrize("target", ["https://evil.example/", "http://localhost:1632/elsewhere", "//evil.example/"])
def test_app_sign_out_only_returns_to_a_registered_address(page: Page, base_url, member, target):
    """APP-08: the reference client's registered return address is http://localhost:1632/ and nothing else."""
    page.goto(f"{base_url}/identity/o/logout?client_id=reference-client&post_logout_redirect_uri={target}")
    assert urllib.parse.urlsplit(page.url).netloc == urllib.parse.urlsplit(base_url).netloc
    expect(page.locator("main")).to_contain_text("post_logout_redirect_uri")  # refused, and says which part
    expect(page.locator("main form button[type=submit]")).to_have_count(0)  # nothing to press that would go there
    page.goto(base_url + "/")
    expect(page.locator("h1")).to_have_text("Profile")  # and nobody was signed out by it


def test_a_disabled_account_gets_nothing_from_an_app_login(page: Page, base_url, reference_client, member, admin_page):
    """APP-09"""
    admin_find_user(admin_page, base_url, member.username)
    admin_page.uncheck("#id_is_active")
    admin_page.locator("input[name=_save]").click()
    expect(admin_page.locator(".messagelist .success")).to_be_visible()

    # Already signed in to Argonauth in this browser: that session is dead too
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/accounts/login/"))
    page.fill("#id_login", member.username)
    page.fill("#id_password", member.password)
    submit(page)
    expect(page).to_have_url(re.compile(re.escape(base_url)))
    expect(page.locator("main")).to_contain_text(re.compile("switched off", re.I))
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/accounts/login/"))


def test_an_app_gets_the_new_names_and_language_and_the_same_id(page: Page, base_url, reference_client, member):
    """APP-10"""
    page.goto(reference_client + "/login")
    before = userinfo(page)
    assert before["display_name"] == member.display_name and before["locale"] == "en"

    page.goto(base_url + "/")
    page.fill("#id_display_name", "Mr. Underhill")
    page.select_option("#id_language", "pl")
    submit(page)
    page.goto(reference_client + "/login")
    proceed(page)  # already signed in when the app asked a second time: in Polish, as the account now is
    after = userinfo(page)
    assert (after["display_name"], after["name"], after["locale"]) == ("Mr. Underhill", "Mr. Underhill", "pl")
    assert after["sub"] == before["sub"] and after["preferred_username"] == member.username
