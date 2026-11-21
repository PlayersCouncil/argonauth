"""An app signing someone in: the contract in mellon-plan 02, "What Apps Are Told"."""
import jwt
import pytest
from django.test import Client as Browser

from links.services import create_link

from .helpers import PASSWORD, authorize, code_from, make_client, make_user, redeem, sign_in_app, userinfo

pytestmark = pytest.mark.django_db


def _link(user, system, external_id, name, proof="password"):
    result = create_link(
        user=user, system=system, external_id=external_id, external_name=name, proof=proof,
        linked_by="test", by_admin=True,
    )
    assert result.outcome == "created"
    return result.link


def test_discovery_document_is_built_from_the_fixed_address_not_the_request(client, settings):
    settings.SITE_URL = "https://auth.lotrtcgpc.net"
    doc = client.get("/.well-known/openid-configuration").json()
    assert doc["issuer"] == "https://auth.lotrtcgpc.net"
    for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri", "end_session_endpoint"):
        assert doc[key].startswith("https://auth.lotrtcgpc.net/"), key
    assert doc["scopes_supported"] == ["openid", "profile", "email", "links"]


def test_signed_out_visitor_is_sent_to_sign_in_and_comes_back():
    make_client()
    browser = Browser()
    response, _ = authorize(browser)
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/login/?next=")
    assert "next=/identity/o/authorize" in response["Location"]


def test_already_signed_in_gets_a_code_with_no_prompt_and_no_consent_page():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, _ = authorize(browser)
    assert response.status_code == 302
    assert response["Location"].startswith("https://app.example/callback?")
    code_from(response)


def test_password_sign_in_then_app_login_end_to_end():
    make_client()
    user = make_user()
    browser = Browser()
    response, verifier = authorize(browser)
    login_url = response["Location"]
    response = browser.post(login_url, {"login": "frodo", "password": PASSWORD})
    assert response.status_code == 302 and "/identity/o/authorize" in response["Location"]
    response = browser.get(response["Location"])
    tokens = redeem(Browser(), code_from(response), verifier).json()
    assert userinfo(tokens["access_token"]).json()["sub"] == str(user.id)


def test_claims():
    make_client()
    user = make_user(display_name="Frodo Baggins", language="cs")
    tokens = sign_in_app(user)
    claims = userinfo(tokens["access_token"]).json()
    assert claims == {
        "sub": str(user.id),
        "preferred_username": "frodo",
        "display_name": "Frodo Baggins",
        "name": "Frodo Baggins",
        "email": "frodo@example.com",
        "email_verified": True,
        "locale": "cs",
        "links": [],
    }
    assert "given_name" not in claims and "family_name" not in claims


def test_sub_survives_username_display_name_and_email_changes():
    make_client()
    user = make_user()
    before = userinfo(sign_in_app(user)["access_token"]).json()
    user.username, user.display_name = "underhill", "Mr. Underhill"
    user.save()
    after = userinfo(sign_in_app(user)["access_token"]).json()
    assert after["sub"] == before["sub"]
    assert (after["preferred_username"], after["display_name"]) == ("underhill", "Mr. Underhill")


def test_scopes_limit_what_is_told():
    make_client()
    user = make_user()
    claims = userinfo(sign_in_app(user, scope="openid")["access_token"]).json()
    assert claims == {"sub": str(user.id)}


def test_id_token_is_signed_names_the_fixed_issuer_and_never_carries_links(client, settings):
    make_client()
    user = make_user()
    _link(user, "gemp", "12345", "Frodo")
    tokens = sign_in_app(user)
    jwks = client.get("/.well-known/jwks.json").json()
    key = jwt.PyJWK(jwks["keys"][0]).key
    claims = jwt.decode(tokens["id_token"], key, algorithms=["RS256"], audience="gemp", issuer=settings.SITE_URL)
    assert claims["sub"] == str(user.id)
    assert claims["preferred_username"] == "frodo"
    assert "links" not in claims


def test_links_claim_shows_only_the_systems_the_client_is_set_up_to_see():
    make_client("gemp", system="gemp", visible={"gemp": "all"})
    make_client("redbook", system="", visible={"tlhh": "all", "cc": "all", "gemp": "primary"})
    make_client("wiki", system="wiki", visible={"wiki": "all"})
    user = make_user()
    _link(user, "gemp", "12345", "Frodo")
    _link(user, "gemp", "67890", "SecretAlt", proof="created")
    _link(user, "tlhh", "881", "frodo_b", proof="email")

    gemp = userinfo(sign_in_app(user, "gemp")["access_token"]).json()["links"]
    assert gemp == [
        {"system": "gemp", "id": "12345", "name": "Frodo", "proof": "password", "primary": True},
        {"system": "gemp", "id": "67890", "name": "SecretAlt", "proof": "created"},
    ]

    redbook = userinfo(sign_in_app(user, "redbook")["access_token"]).json()["links"]
    assert {"system": "gemp", "id": "12345", "name": "Frodo", "proof": "password", "primary": True} in redbook
    assert {"system": "tlhh", "id": "881", "name": "frodo_b", "proof": "email", "primary": True} in redbook
    assert not any(link["id"] == "67890" for link in redbook)  # never a person's other Gemp accounts

    assert userinfo(sign_in_app(user, "wiki")["access_token"]).json()["links"] == []


def test_links_are_not_told_without_the_links_scope():
    make_client()
    user = make_user()
    _link(user, "gemp", "12345", "Frodo")
    claims = userinfo(sign_in_app(user, scope="openid profile")["access_token"]).json()
    assert "links" not in claims


def test_a_client_that_sees_no_systems_cannot_request_the_links_scope():
    make_client("plain", system="", visible={})
    browser = Browser()
    browser.force_login(make_user())
    response, _ = authorize(browser, client_id="plain", scope="openid links")
    assert "code=" not in response.get("Location", "")


def test_disabled_account_cannot_sign_in_to_apps_and_its_tokens_stop_working():
    make_client()
    user = make_user()
    tokens = sign_in_app(user)
    user.is_active = False
    user.save()
    assert userinfo(tokens["access_token"]).status_code in (401, 403)
    browser = Browser()
    response = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert "_auth_user_id" not in browser.session


def test_code_cannot_be_used_twice():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser)
    code = code_from(response)
    assert redeem(Browser(), code, verifier).status_code == 200
    assert redeem(Browser(), code, verifier).status_code == 400


def test_wrong_client_secret_is_refused():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser)
    assert redeem(Browser(), code_from(response), verifier, secret="wrong").status_code in (400, 401)


def test_code_is_bound_to_the_client_it_was_issued_to():
    make_client("gemp")
    make_client("wiki", system="wiki", visible={"wiki": "all"})
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser, client_id="gemp")
    assert redeem(Browser(), code_from(response), verifier, client_id="wiki").status_code == 400
