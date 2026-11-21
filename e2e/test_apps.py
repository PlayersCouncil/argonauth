"""An app (the reference client) signing people in through Argonauth."""
import json
import re

from playwright.sync_api import Page, expect

from .conftest import SEED_PASSWORD, dummy_sign_in, new_uid, submit


def userinfo(page: Page):
    return json.loads(page.locator("pre").last.inner_text()) if page.locator("pre").count() == 1 else json.loads(
        page.locator("h2:has-text('Who this is') + pre").inner_text()
    )


def test_app_login_from_signed_out_then_silently_then_sign_out(page: Page, base_url, reference_client):
    page.goto(reference_client)
    page.get_by_role("link", name="Sign in with Argonauth").click()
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

    # Again, with the Argonauth session alive: no page shown at all
    page.goto(reference_client + "/login")
    expect(page).to_have_url(re.compile(re.escape(reference_client) + r"/callback"))
    assert userinfo(page)["sub"] == info["sub"]

    # Sign-out from the app: Argonauth asks, then returns to the app
    page.goto(reference_client + "/logout")
    expect(page).to_have_url(re.compile(re.escape(base_url) + r"/identity/o/logout"))
    submit(page)
    expect(page).to_have_url(reference_client + "/")
    page.goto(base_url + "/")
    expect(page).to_have_url(re.compile(r"/accounts/login/"))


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

    # Shown on the Linked Accounts screen
    page.goto(base_url + "/linked/")
    expect(page.locator(".system[data-system=gemp]")).to_contain_text("E2E " + external_id)

    # A proof Gemp may not assert
    page.goto(reference_client + "/login")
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
