"""The 2026-11-23 audit: the sign-in provider (R-12, R-28, R-29, R-30)."""
import base64
import json
import time
from datetime import timedelta
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from django.core.management import call_command
from django.test import Client as Browser
from django.utils import timezone

from allauth.idp.oidc.models import Client

from oidc.clients import save_client

from .helpers import PASSWORD, authorize, code_from, make_client, make_user, proceed, redeem

pytestmark = pytest.mark.django_db
DAYS = 86400


def claims(tokens):
    part = tokens["id_token"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def signed_in_twenty_days_ago():
    """A browser whose session really is that old: its sign-in is on record, twenty days back."""
    user = make_user()
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).status_code == 302
    session = browser.session
    for record in session["account_authentication_methods"]:
        record["at"] -= 20 * DAYS
    session.save()
    return browser, user


def follow_to_reauthentication(browser, response):
    """Through this server's own "stamp the request" hop to the password page. Returns (page address, stamped request)."""
    assert response.status_code == 302 and response["Location"].startswith("/identity/o/authorize?")
    stamped = response["Location"]
    response = browser.get(stamped)
    assert response.status_code == 302 and response["Location"].startswith("/accounts/reauthenticate/?next="), response["Location"]
    assert unquote(parse_qs(urlsplit(response["Location"]).query)["next"][0]) == unquote(stamped)
    return response["Location"], stamped


# --- auth_time, prompt=login, max_age ---------------------------------------------------------

def test_every_id_token_says_when_the_session_authenticated():
    make_client()
    browser, _ = signed_in_twenty_days_ago()
    response, verifier = authorize(browser)
    response = proceed(browser, response)  # signed in long before the app asked: "Sign in to Gemp as Frodo?"
    told = claims(redeem(Browser(), code_from(response), verifier).json())["auth_time"]
    assert abs(told - (time.time() - 20 * DAYS)) < 60


@pytest.mark.parametrize("ask", [{"prompt": "login"}, {"max_age": "0"}, {"max_age": "3600"}])
def test_asking_for_a_fresh_sign_in_gets_one_and_the_return_address_is_no_way_round(ask):
    make_client()
    browser, _ = signed_in_twenty_days_ago()
    response, verifier = authorize(browser, **ask)
    page, stamped = follow_to_reauthentication(browser, response)
    # Opening the return address without entering the password leads back to the password page
    assert browser.get(stamped)["Location"].startswith("/accounts/reauthenticate/")
    # The password, entered now, lets the same request through
    assert browser.post(page, {"password": PASSWORD})["Location"] == stamped
    done = browser.get(stamped)
    told = claims(redeem(Browser(), code_from(done), verifier).json())["auth_time"]
    assert time.time() - told < 60


def test_a_session_young_enough_for_max_age_is_not_asked_for_its_password_again():
    make_client()
    browser, _ = signed_in_twenty_days_ago()
    response, _ = authorize(browser, max_age=str(30 * DAYS))
    # ...only whose sign-in this is, as any browser signed in before the app asked (test_sign_in_as.py)
    assert "code=" in proceed(browser, response)["Location"]


def test_prompt_login_for_someone_signed_out_is_an_ordinary_sign_in():
    make_client()
    make_user()
    browser = Browser()
    response, verifier = authorize(browser, prompt="login")
    stamped = response["Location"]
    to_sign_in = browser.get(stamped)
    assert to_sign_in["Location"].startswith("/accounts/login/?next=")
    assert browser.post(to_sign_in["Location"], {"login": "frodo", "password": PASSWORD})["Location"] == stamped
    assert "code=" in browser.get(stamped)["Location"]


def test_a_stamp_nobody_here_signed_is_ignored():
    make_client()
    browser, _ = signed_in_twenty_days_ago()
    response, _ = authorize(browser, prompt="login", argonauth_asked_at="1:forged")
    follow_to_reauthentication(browser, response)


def test_discovery_says_what_is_offered(client):
    document = client.get("/.well-known/openid-configuration").json()
    assert "auth_time" in document["claims_supported"] and document["prompt_values_supported"] == ["none", "login"]


# --- R-30: prompt=none ---------------------------------------------------------------------------

def test_prompt_none_signs_in_someone_who_is_signed_in_here_and_nobody_else():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, _ = authorize(browser, prompt="none")
    assert "code" in parse_qs(urlsplit(response["Location"]).query)
    response, _ = authorize(Browser(), prompt="none")
    assert parse_qs(urlsplit(response["Location"]).query)["error"] == ["login_required"]


# --- R-29 ------------------------------------------------------------------------------------------

def test_a_code_issued_just_before_the_account_was_disabled_is_refused():
    make_client()
    user = make_user()
    browser = Browser()
    browser.force_login(user)
    response, verifier = authorize(browser)
    user.is_active = False
    user.save()
    answer = redeem(Browser(), code_from(response), verifier)
    assert answer.status_code == 400 and answer.json() == {"error": "invalid_grant"}


# --- R-28: after sign-out ------------------------------------------------------------------------------

def sign_out(browser, client_id, uri):
    return browser.get("/identity/o/logout", {"client_id": client_id, "post_logout_redirect_uri": uri, "state": "s"})


@pytest.mark.parametrize("registered", [["https://rb.example/signed-out"], []])
@pytest.mark.parametrize("asked", [
    "https://rb.example/signed-out?next=https://evil.example/", "https://rb.example/other", "https://rb.example/callback",
    "https://evil.example/signed-out",
])
def test_after_sign_out_people_are_sent_only_to_an_address_the_app_registered_exactly(registered, asked):
    save_client(client_id="redbook", name="Red Book", redirect_uris=["https://rb.example/callback"], post_logout_uris=registered)
    browser = Browser()
    browser.force_login(make_user())
    form = {"client_id": "redbook", "post_logout_redirect_uri": asked, "action": "logout", "csrfmiddlewaretoken": "x"}
    for refused in (sign_out(Browser(), "redbook", asked), sign_out(browser, "redbook", asked), browser.post("/identity/o/logout", form)):
        assert refused.status_code == 400 and b"post_logout_redirect_uri" in refused.content
        assert "Location" not in refused
    assert "_auth_user_id" in browser.session  # and nobody was signed out by it


def test_an_id_token_says_which_app_is_asking_when_client_id_is_left_out():
    make_client()
    save_client(client_id="gemp", name="Gemp", redirect_uris=["https://app.example/callback"], post_logout_uris=["https://app.example/out"])
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser)
    hint = redeem(Browser(), code_from(response), verifier).json()["id_token"]
    done = browser.get("/identity/o/logout", {"id_token_hint": hint, "post_logout_redirect_uri": "https://app.example/out"})
    assert done["Location"] == "https://app.example/out" and "_auth_user_id" not in browser.session
    refused = Browser().get("/identity/o/logout", {"id_token_hint": hint, "post_logout_redirect_uri": "https://app.example/out?x=1"})
    assert refused.status_code == 400


def test_the_registered_address_itself_still_works():
    save_client(client_id="redbook", name="Red Book", redirect_uris=["https://rb.example/callback"], post_logout_uris=["https://rb.example/signed-out"])
    assert sign_out(Browser(), "redbook", "https://rb.example/signed-out")["Location"] == "https://rb.example/signed-out?state=s"


# --- R-12: saving a client again -------------------------------------------------------------------------

def test_saving_a_client_again_keeps_what_was_not_mentioned():
    from io import StringIO

    def save(*extra):
        out = StringIO()
        call_command("client", "save", "gemp", "--name", "Gemp", "--redirect-uri", "https://play.example/cb", *extra, stdout=out)
        return out.getvalue()

    save("--post-logout-uri", "https://play.example/out", "--system", "gemp", "--visible", "gemp")
    said = save()  # as the documented examples do, to change the name or a redirect address
    client = Client.objects.get(pk="gemp")
    assert client.get_post_logout_redirect_uris() == ["https://play.example/out"]
    assert (client.argonauth.system, client.argonauth.visible_systems) == ("gemp", {"gemp": "all"})
    assert "post-logout  https://play.example/out" in said and "asserts      gemp" in said
    save("--post-logout-uri", "none", "--visible", "none", "--system", "none")
    client = Client.objects.get(pk="gemp")
    assert client.get_post_logout_redirect_uris() == [] and (client.argonauth.system, client.argonauth.visible_systems) == ("", {})
