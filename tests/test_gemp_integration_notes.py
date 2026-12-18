"""What Gemp's integration relies on.

Each test is one of that document's requests. They are here so that an allauth upgrade or a
settings change that breaks Gemp fails a test in this repository first.
"""
import io
import json
import re
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from django.test import Client as Browser

from links.models import Link, LinkEvent
from links.systems import SYSTEMS

from .helpers import (
    PASSWORD, REDIRECT, authorize, basic, code_from, make_client, make_user, proceed, redeem, sign_in_app, userinfo,
)
from .test_hardening import staff_browser
from .test_settings import PROD, load

pytestmark = pytest.mark.django_db


def claims_of(id_token):
    return jwt.decode(id_token, options={"verify_signature": False})


# --- Request 3: nonce ------------------------------------------------------------

def test_the_nonce_sent_at_authorize_comes_back_in_the_id_token():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser, nonce="n0nce-from-gemp")
    tokens = redeem(Browser(), code_from(response), verifier).json()
    assert claims_of(tokens["id_token"])["nonce"] == "n0nce-from-gemp"
    # A second sign-in has its own nonce, not the first one's. (Second and third trips by a
    # browser already signed in: each is asked whose sign-in it is first.)
    response, verifier = authorize(browser, nonce="another")
    response = proceed(browser, response)
    assert claims_of(redeem(Browser(), code_from(response), verifier).json()["id_token"])["nonce"] == "another"
    # None sent, none made up
    response, verifier = authorize(browser)
    response = proceed(browser, response)
    assert "nonce" not in claims_of(redeem(Browser(), code_from(response), verifier).json()["id_token"])


# --- Request 4: the ID token with Basic client authentication ----------------------

def test_the_token_answer_has_an_id_token_when_the_client_authenticates_with_basic():
    """allauth before 65.20.0 left it out in exactly this case; Gemp treats that as a failed sign-in."""
    make_client()
    browser = Browser()
    user = make_user()
    browser.force_login(user)
    response, verifier = authorize(browser, scope="openid profile links")
    answer = Browser().post(
        "/identity/o/api/token",
        {"grant_type": "authorization_code", "code": code_from(response), "redirect_uri": REDIRECT, "code_verifier": verifier},
        HTTP_AUTHORIZATION=basic("gemp", "s3cret"),  # and nothing about the client in the body
    )
    assert answer.status_code == 200
    body = answer.json()
    assert set(body) >= {"access_token", "id_token", "token_type", "expires_in"}
    assert body["expires_in"] == 600  # request 10: ten minutes
    claims = claims_of(body["id_token"])
    assert claims["sub"] == str(user.pk) and claims["aud"] == "gemp"


# --- Request 5: no limit on gemp links ---------------------------------------------

def test_a_person_can_have_any_number_of_gemp_accounts():
    assert SYSTEMS["gemp"].max_per_account is None
    make_client()
    user = make_user()
    token = sign_in_app(user)["access_token"]
    outcomes = set()
    for n in range(15):
        response = Browser().post(
            "/api/v1/links", json.dumps({"external_id": str(1000 + n), "external_name": f"Alias{n}", "proof": "created"}),
            content_type="application/json", HTTP_AUTHORIZATION=basic(), HTTP_X_ARGONAUTH_USER_TOKEN=token,
        )
        outcomes.add(response.status_code)
    assert outcomes == {201} and Link.objects.filter(user=user, system="gemp").count() == 15
    # All fifteen come back at the next sign-in, the first one primary
    links = userinfo(sign_in_app(user)["access_token"]).json()["links"]
    assert len(links) == 15 and [link.get("primary", False) for link in links].count(True) == 1


# --- Request 7: the lookup is on Gemp's sign-in path ------------------------------

def lookup(external_id, secret="s3cret"):
    return Browser().get(f"/api/v1/links/{external_id}", HTTP_AUTHORIZATION=basic("gemp", secret))


def test_an_app_can_look_links_up_300_times_a_minute_from_one_address(settings):
    """Every call from Gemp's server comes from one address. The per-address limit counts
    wrong secrets only; before 2026-11-23 it counted every call and cut Gemp off at 60."""
    assert settings.LINK_API_RATE_LIMITS["per_client"][0] >= 300
    make_client()
    user = make_user()
    Link.objects.create(user=user, system="gemp", external_id="77", external_name="Frodo", proof="created", linked_by="gemp")
    codes = [lookup("77").status_code for _ in range(300)]
    assert codes == [200] * 300


def test_wrong_secrets_from_an_address_are_still_cut_off_and_right_ones_are_not_counted(settings):
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "auth_per_ip": (5, 60)}
    make_client()
    for _ in range(10):
        assert lookup("77").status_code == 200  # right secret: never counted
    assert [lookup("77", secret="guess").status_code for _ in range(5)] == [401] * 5
    assert lookup("77", secret="guess").status_code == 429
    # The address is turned away, except with a right secret (Decision 6): the app on the
    # same server is not cut off by another's stale secret
    assert lookup("77").status_code == 200


def test_a_lookup_says_whose_the_link_is_or_that_there_is_none():
    make_client()
    user = make_user()
    assert lookup("77").json() == {"linked": False, "system": "gemp", "id": "77"}
    Link.objects.create(user=user, system="gemp", external_id="77", external_name="Frodo", proof="admin", linked_by="admin:root")
    body = lookup("77").json()
    assert body["linked"] is True and body["sub"] == str(user.pk)


# --- Request 6: admin links are routine --------------------------------------------

def test_an_admin_links_a_gemp_account_from_the_persons_page_with_a_reason():
    browser = staff_browser()
    frodo = make_user("frodo")
    page = browser.get(f"/admin/accounts/user/{frodo.pk}/change/").content.decode()
    assert f'href="/admin/links/link/add/?user={frodo.pk}&amp;system=gemp">Link An Old Account</a>' in page
    form = browser.get(f"/admin/links/link/add/?user={frodo.pk}&system=gemp").content.decode()
    assert re.search(rf'<option value="{frodo.pk}" selected', form)  # the person is filled in
    assert re.search(r'<option value="gemp" selected', form)
    for field in ("external_id", "external_name", "reason"):
        assert f'name="{field}"' in form  # all on the one page

    data = {"user": str(frodo.pk), "system": "gemp", "external_id": "4242", "external_name": "RingBearer"}
    assert browser.post("/admin/links/link/add/", data).status_code == 200  # no reason: not made
    assert not Link.objects.exists()
    assert browser.post("/admin/links/link/add/", {**data, "reason": "Named three decks; lost password"}).status_code == 302
    link = Link.objects.get()
    assert (link.external_id, link.proof, link.linked_by) == ("4242", "admin", "admin:root")
    event = LinkEvent.objects.filter(action="admin").latest("at")
    assert (event.outcome, event.proof) == ("created", "admin: Named three decks; lost password")

    # Usable at the person's next sign-in to Gemp: in userinfo, and in Gemp's per-alias check
    make_client()
    links = userinfo(sign_in_app(frodo)["access_token"]).json()["links"]
    assert [(link["id"], link["name"], link["proof"]) for link in links] == [("4242", "RingBearer", "admin")]
    assert lookup("4242").json()["sub"] == str(frodo.pk)


# --- Request 2: sign-out from Gemp's list -------------------------------------------

LOGOUT = "/identity/o/logout"


def gemp_with_logout(address="https://play.lotrtcgpc.net/gemp-lotr/ng/login"):
    from oidc.clients import save_client

    save_client(client_id="gemp", name="Gemp", redirect_uris=[REDIRECT], post_logout_uris=[address],
                system="gemp", visible={"gemp": "all"}, secret="s3cret")
    return address


def test_sign_out_with_the_persons_id_token_ends_the_session_without_asking():
    """Ketura, 2026-11-23: the person pressed Log Out in the app already."""
    address = gemp_with_logout()
    frodo = make_user("frodo")
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    id_token = sign_in_app(frodo)["id_token"]
    done = browser.get(LOGOUT, {"client_id": "gemp", "post_logout_redirect_uri": address, "state": "from-gemp",
                                "id_token_hint": id_token})
    assert done.status_code == 302
    back = urlsplit(done["Location"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == address and parse_qs(back.query) == {"state": ["from-gemp"]}
    assert browser.get("/")["Location"].startswith("/accounts/login/")


def test_sign_out_without_a_token_or_with_someone_elses_still_asks():
    """Any site can link to the sign-out address; only the app the person signed in to has their token."""
    address = gemp_with_logout()
    frodo, sam = make_user("frodo"), make_user("sam")
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    params = {"client_id": "gemp", "post_logout_redirect_uri": address, "state": "from-gemp"}

    for extra in ({}, {"id_token_hint": sign_in_app(sam)["id_token"]}):
        asked = browser.get(LOGOUT, {**params, **extra})
        assert asked.status_code == 200 and b"csrfmiddlewaretoken" in asked.content, extra
        assert browser.get("/").status_code == 200  # still signed in: asking is not doing
    assert browser.get(LOGOUT, {**params, "id_token_hint": "not.a.token"}).status_code in (200, 400)
    assert browser.get("/").status_code == 200

    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', asked.content.decode()).group(1)
    done = browser.post(LOGOUT, {**params, "csrfmiddlewaretoken": token, "action": "logout"})
    assert done.status_code == 302 and done["Location"] == address + "?state=from-gemp"
    assert browser.get("/")["Location"].startswith("/accounts/login/")


def test_sign_out_for_someone_already_signed_out_goes_straight_back():
    address = gemp_with_logout()
    response = Browser().get(LOGOUT, {"client_id": "gemp", "post_logout_redirect_uri": address, "state": "s"})
    assert response.status_code == 302 and response["Location"] == address + "?state=s"


# --- Request 9: an app in another container, on a dev machine ----------------------

def test_on_a_dev_machine_the_api_answers_at_the_docker_host_with_the_public_issuer(settings):
    assert "host.docker.internal" in settings.ALLOWED_HOSTS
    make_client()
    app = Browser(HTTP_HOST="host.docker.internal:1630")
    discovery = app.get("/.well-known/openid-configuration")
    assert discovery.status_code == 200
    document = discovery.json()
    # Whatever name it was asked at, it names itself by the one public address
    assert document["issuer"] == settings.SITE_URL
    assert document["token_endpoint"].startswith(settings.SITE_URL)
    assert app.get("/.well-known/jwks.json").status_code == 200
    assert app.get("/api/v1/links/1", HTTP_AUTHORIZATION=basic()).status_code == 200
    token = sign_in_app(make_user())
    assert claims_of(token["id_token"])["iss"] == settings.SITE_URL
    assert app.get("/identity/o/api/userinfo", HTTP_AUTHORIZATION=f"Bearer {token['access_token']}").status_code == 200
    assert Browser(HTTP_HOST="evil.example").get("/.well-known/openid-configuration").status_code == 400


def test_extra_host_names_are_refused_outside_a_dev_machine():
    refused = load({**PROD, "ARGONAUTH_EXTRA_HOSTS": "host.docker.internal"})
    assert refused.returncode != 0 and "ARGONAUTH_EXTRA_HOSTS" in refused.stderr


# --- Request 10: a disabled account -------------------------------------------------

def test_a_disabled_account_cannot_start_a_sign_in_and_its_tokens_stop_working():
    make_client()
    frodo = make_user("frodo")
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    access = sign_in_app(frodo)["access_token"]
    assert userinfo(access).status_code == 200
    frodo.is_active = False
    frodo.save()
    response, _ = authorize(browser)
    assert response.status_code == 302 and "code=" not in response["Location"]
    assert userinfo(access).status_code in (401, 403)


def test_a_remembered_secret_is_forgotten_when_it_is_rotated_and_a_wrong_one_is_never_remembered():
    from unittest import mock

    from django.core.management import call_command

    from allauth.idp.oidc.models import Client

    make_client()
    with mock.patch.object(Client, "check_secret", autospec=True, side_effect=Client.check_secret) as hashed:
        assert lookup("1").status_code == 200
        assert lookup("1").status_code == 200  # remembered: no second slow check
    assert hashed.call_count == 1
    assert lookup("1", secret="guess").status_code == 401
    assert lookup("1", secret="guess").status_code == 401  # still wrong the second time
    call_command("client", "rotate-secret", "gemp", stdout=io.StringIO())
    assert lookup("1").status_code == 401  # the old secret, at once
