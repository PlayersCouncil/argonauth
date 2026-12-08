"""Ketura's review of 2026-11-22, item by item."""
import re

import pytest
from django.test import Client as Browser

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from accounts.models import AccountEvent

from .helpers import PASSWORD, dummy_login, make_user
from .test_pages import signed_in_browser

pytestmark = pytest.mark.django_db


def main(body):
    return body.split("<main", 1)[1].split("</main>", 1)[0]


def row(body, marker):
    """The table row containing `marker`."""
    return next(r for r in re.findall(r"<tr[^>]*>.*?</tr>", body, re.S) if marker in r)


# --- General -----------------------------------------------------------------

def test_header_and_footer_contents_sit_inside_a_bar_no_wider_than_the_site(client):
    body = client.get("/accounts/login/").content.decode()
    assert re.search(r'<header class="top">\s*<div class="bar">', body)
    assert re.search(r'<footer class="foot">\s*<div class="bar">', body)


def test_language_picker_acts_on_choice_with_no_change_button(client):
    body = client.get("/accounts/login/").content.decode()
    assert re.search(r'<button type="submit" name="language" value="fr" lang="fr" translate="no">Français</button>', body)
    assert ">Change<" not in body and "<select" not in body  # each language is a button: tests/test_language_picker.py


def test_staff_see_an_admin_dashboard_link_before_their_name():
    body = signed_in_browser(make_user("root", "Root", is_staff=True)).get("/").content.decode()
    who = body.split('<span class="who">', 1)[1].split("Sign Out", 1)[0]
    assert re.search(r'<a href="/admin/">Admin Dashboard</a>\s*<span class="dot"[^>]*>&middot;</span>\s*<span class="top-user" translate="no">Root</span>', who)


def test_everyone_else_sees_no_admin_link():
    body = signed_in_browser().get("/").content.decode()
    assert "Admin Dashboard" not in body


def test_one_confirmation_dialog_is_on_every_page_and_no_browser_popups_are_used(client):
    for path in ("/accounts/login/", "/privacy/"):
        assert '<dialog id="confirm-dialog"' in client.get(path).content.decode()
    # allauth's own script used window.confirm(); it is no longer loaded anywhere
    browser = signed_in_browser()
    for path in ("/accounts/email/", "/accounts/3rdparty/"):
        body = browser.get(path).content.decode()
        assert "account/js/account.js" not in body and "onload.js" not in body
    from pathlib import Path

    script = (Path(__file__).resolve().parent.parent / "app" / "static" / "argonauth.js").read_text()
    for popup in ("confirm(", "alert(", "prompt("):
        assert popup not in script.replace("data-confirm", "")


def test_no_transitions_to_flash_on_load():
    from pathlib import Path

    static = Path(__file__).resolve().parent.parent / "app" / "static"
    css = "".join((static / name).read_text() for name in ("tokens.css", "bars.css", "argonauth.css"))
    assert "transition" not in css and "animation" not in css


def test_four_surfaces_gutter_black_then_bar_page_menu_each_brighter():
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "app" / "static" / "tokens.css").read_text()

    def luminance(name):
        value = re.search(rf"--{name}:\s*#([0-9a-f]{{6}})", css).group(1)
        r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    gutter, bar, page, menu = (luminance(n) for n in ("gutter", "bar", "page", "menu"))
    assert gutter == 0 and gutter < bar < page < menu

    def contrast(a, b):
        hi, lo = max(a, b), min(a, b)
        return (hi + 0.05) / (lo + 0.05)

    # Each step is a visible one, and text reads on all three surfaces that carry it (WCAG AA is 4.5)
    assert contrast(bar, gutter) > 1.12 and contrast(page, bar) > 1.12 and contrast(menu, page) > 1.12
    for surface in (bar, page, menu):
        assert contrast(luminance("text"), surface) > 7
        assert contrast(luminance("text-dim"), surface) > 4.5


# --- Sign In / Register ------------------------------------------------------

@pytest.mark.parametrize("path,current", [("/accounts/login/", "Sign In"), ("/accounts/signup/", "Register")])
def test_sign_in_and_register_are_two_tabs(client, path, current):
    body = client.get(path).content.decode()
    tabs = body.split('<nav class="tabs"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r">([^<]+)</a>", tabs) == ["Sign In", "Register"]
    assert re.search(rf'aria-current="page">{current}</a>', tabs)
    assert tabs.count('aria-current="page"') == 1
    assert "Create an account" not in body and "Already have an account" not in body


# --- Profile -----------------------------------------------------------------

def test_profile_does_not_show_the_account_id():
    user = make_user()
    body = signed_in_browser(user).get("/").content.decode()
    assert str(user.pk) not in body and "Account ID" not in body


# --- Email Addresses ---------------------------------------------------------

@pytest.fixture
def three_addresses():
    user = make_user()  # frodo@example.com: primary, verified
    EmailAddress.objects.create(user=user, email="second@example.com", verified=True, primary=False)
    EmailAddress.objects.create(user=user, email="third@example.com", verified=False, primary=False)
    return user, signed_in_browser(user)


def buttons(html):
    return [b.strip() for b in re.findall(r"<button[^>]*>([^<]+)</button>", html)]


def test_email_addresses_is_a_table_with_each_button_only_where_it_does_something(three_addresses):
    _, browser = three_addresses
    body = main(browser.get("/accounts/email/").content.decode())
    assert 'type="radio"' not in body
    assert buttons(row(body, "frodo@example.com")) == []  # the primary: nothing to do, and no Remove
    assert buttons(row(body, "second@example.com")) == ["Make Primary", "Remove"]
    assert buttons(row(body, "third@example.com")) == ["Send Again", "Remove"]
    assert 'data-confirm="Remove second@example.com from your account?"' in row(body, "second@example.com")


def post_email(browser, **data):
    response = browser.post("/accounts/email/", data)
    if response.status_code == 302 and "/accounts/reauthenticate/" in response["Location"]:
        response = browser.post(response["Location"], {"password": PASSWORD}, follow=True)
    return response


def test_email_row_buttons_work(three_addresses):
    user, browser = three_addresses
    post_email(browser, email="second@example.com", action_primary="")
    assert user.emailaddress_set.get(primary=True).email == "second@example.com"
    post_email(browser, email="third@example.com", action_remove="")
    assert not user.emailaddress_set.filter(email="third@example.com").exists()


def test_the_primary_address_cannot_be_removed_even_by_a_hand_made_request(three_addresses):
    user, browser = three_addresses
    post_email(browser, email="frodo@example.com", action_remove="")
    assert user.emailaddress_set.filter(email="frodo@example.com", primary=True).exists()


# --- Connected Logins --------------------------------------------------------

def test_connected_logins_wording_and_table():
    user = make_user()
    SocialAccount.objects.create(user=user, provider="dummy", uid="77", extra_data={"email": "frodo@elsewhere.example"})
    body = main(signed_in_browser(user).get("/accounts/3rdparty/").content.decode())
    assert (
        "You can use the below accounts to sign in to this PC account.  They are used for "
        "signing in only; we do not access information on these accounts." in body
    )
    assert "<h2>Add Third-Party Login</h2>" in body and "Connect Another Login" not in body
    assert 'type="radio"' not in body
    entry = row(body, "frodo@elsewhere.example")
    assert buttons(entry) == ["Remove"]
    assert 'data-confirm="Remove Dummy? You will no longer be able to sign in with it."' in entry


def test_connected_login_row_remove_works():
    user = make_user()
    account = SocialAccount.objects.create(user=user, provider="dummy", uid="77")
    browser = signed_in_browser(user)
    response = browser.post("/accounts/3rdparty/", {"account": account.pk})
    if "/accounts/reauthenticate/" in response.get("Location", ""):
        browser.post(response["Location"], {"password": PASSWORD}, follow=True)
    assert not SocialAccount.objects.exists()


# --- The Dummy provider ------------------------------------------------------

def test_dummy_sign_in_asks_for_a_username_and_password_and_nothing_else(client):
    response = client.post("/accounts/dummy/login/", {"process": "login"})
    form = main(client.get(response["Location"]).content.decode())
    asked = re.findall(r'<input type="(?!hidden)[^"]*" name="([^"]+)"', form)
    assert asked == ["username", "password"]


def test_dummy_username_becomes_an_example_address(client):
    response = client.post("/accounts/dummy/login/", {"process": "login"})
    response = client.post(response["Location"], {"username": "Merry", "password": "whatever"})
    assert response["Location"] == "/accounts/3rdparty/signup/"
    assert b'value="merry@example.com"' in client.get(response["Location"]).content


# --- Two-Factor Authentication -----------------------------------------------

def test_two_factor_page_explains_itself():
    body = main(signed_in_browser().get("/accounts/2fa/").content.decode())
    assert (
        "Two-Factor Authentication is an optional additional layer of security on top of the use of your "
        "password.  You can link an authenticator app of your choice here; when set you will be prompted to "
        "provide its code whenever you sign in, in addition to your password." in body
    )


# --- Privacy: the page, and the code keeping its promises --------------------

def test_privacy_page_is_keturas_wording(client):
    body = client.get("/privacy/").content.decode()
    for heading in ("What We Keep", "What We Share", "Removing Your Data"):
        assert f">{heading}</h2>" in body
    assert "It permits you to have a single account across all PC applications." in body
    assert "part of the community&#x27;s heritage" in body or "part of the community's heritage" in body


def test_what_a_provider_sends_is_kept_and_the_privacy_page_says_so(client):
    """Ketura, 2026-11-22: keep the provider's answer as allauth stores it; the page describes it."""
    response = dummy_login(client, 4242, "merry@example.com")
    client.post(response["Location"], {"username": "merry", "display_name": "Merry", "email": "merry@example.com"})
    account = SocialAccount.objects.get()
    assert account.uid == "4242"
    assert account.extra_data["email"] == "merry@example.com" and len(account.extra_data) > 1
    body = client.get("/privacy/").content.decode()
    assert "various other account-related details" in body and "nothing else from it" not in body


def kinds(user):
    return list(AccountEvent.objects.filter(user=user).order_by("at", "pk").values_list("kind", "detail"))


def test_sign_ins_and_account_changes_are_recorded_with_the_address():
    user = make_user()
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, REMOTE_ADDR="203.0.113.7")
    event = AccountEvent.objects.get(user=user, kind="signed_in")
    assert event.ip == "203.0.113.7"

    browser.post("/", {"display_name": "Mr. Underhill", "language": "fr", "username": "frodo"})
    assert ("display_name_changed", "Frodo Baggins -> Mr. Underhill") in kinds(user)
    assert ("language_changed", "en -> fr") in kinds(user)

    response = browser.post("/accounts/email/", {"email": "new@example.com", "action_add": ""})
    browser.post(response["Location"], {"password": PASSWORD}, follow=True)
    assert ("email_added", "new@example.com") in kinds(user)

    browser.post(
        "/accounts/password/change/",
        {"oldpassword": PASSWORD, "password1": "another long passphrase 3", "password2": "another long passphrase 3"},
    )
    assert "password_changed" in dict(kinds(user))


def test_connecting_and_removing_a_login_and_admin_changes_are_recorded():
    user = make_user()
    browser = Browser()
    dummy_login(browser, 77, "frodo@example.com")
    browser.post("/accounts/connect-existing/", {"action": "password", "pw-password": PASSWORD})
    assert ("login_connected", "dummy") in kinds(user)

    user.refresh_from_db()
    user.username = "underhill"  # as an admin would, in the admin
    user.is_active = False
    user.save()
    assert ("username_changed", "frodo -> underhill") in kinds(user)
    assert "disabled" in dict(kinds(user))


def test_erasing_an_account_leaves_no_trail_of_what_it_was():
    from accounts.erasure import erase

    user = make_user()
    signed_in_browser(user)
    assert AccountEvent.objects.filter(user=user).exists()
    erase(user)
    assert not AccountEvent.objects.exists()
