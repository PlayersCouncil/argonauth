"""mellon-plan 01, "What Is Switched Off": each of these must stay an error."""
import pytest
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import Client as Browser

from allauth.idp.oidc.models import Client, Token

from oidc.clients import save_client

from .helpers import authorize, basic, code_from, make_client, make_user, redeem

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "path",
    [
        "/identity/o/device",              # device flow, the page
        "/identity/o/api/device/code",     # device flow, the API
        "/identity/o/api/revoke",
        "/identity/o/api/introspect",
        "/identity/o/api/clients",         # dynamic client registration
        "/_allauth/browser/v1/config",     # headless API
        "/_allauth/app/v1/config",
    ],
)
def test_endpoint_does_not_exist(client, path):
    assert client.get(path).status_code == 404
    assert client.post(path).status_code == 404


def test_discovery_advertises_only_the_one_flow(client):
    doc = client.get("/.well-known/openid-configuration").json()
    assert doc["response_types_supported"] == ["code"]
    assert doc["grant_types_supported"] == ["authorization_code"]
    assert doc["code_challenge_methods_supported"] == ["S256"]
    for absent in (
        "device_authorization_endpoint", "revocation_endpoint", "introspection_endpoint", "registration_endpoint",
    ):
        assert absent not in doc


def _signed_in():
    browser = Browser()
    browser.force_login(make_user())
    return browser


@pytest.mark.parametrize("response_type", ["token", "id_token", "id_token token", "code token", "code id_token"])
def test_implicit_and_hybrid_flows_are_refused(response_type):
    make_client()
    response, _ = authorize(_signed_in(), response_type=response_type)
    location = response.get("Location", "")
    assert "access_token=" not in location and "id_token=" not in location and "code=" not in location


def test_authorization_without_pkce_is_refused():
    make_client()
    response, _ = authorize(_signed_in(), code_challenge=None, code_challenge_method=None)
    assert response.status_code == 400
    assert "Location" not in response


def test_authorization_with_plain_pkce_is_refused():
    make_client()
    response, _ = authorize(_signed_in(), code_challenge_method="plain")
    assert response.status_code == 400


def test_token_without_the_pkce_verifier_is_refused():
    make_client()
    response, verifier = authorize(_signed_in())
    assert redeem(Browser(), code_from(response), None).status_code == 400


def test_token_with_the_wrong_pkce_verifier_is_refused():
    make_client()
    response, verifier = authorize(_signed_in())
    assert redeem(Browser(), code_from(response), "x" * 64).status_code == 400


@pytest.mark.parametrize(
    "grant_type",
    ["client_credentials", "refresh_token", "password", "urn:ietf:params:oauth:grant-type:device_code"],
)
def test_other_grant_types_are_refused(grant_type):
    make_client()
    response = Browser().post(
        "/identity/o/api/token",
        {"grant_type": grant_type, "refresh_token": "x", "device_code": "x", "username": "frodo", "password": "x"},
        HTTP_AUTHORIZATION=basic(),
    )
    assert response.status_code in (400, 401)
    assert "access_token" not in response.json()


@pytest.mark.parametrize("scope", ["openid profile email links", "openid offline_access"])
def test_no_refresh_token_is_ever_issued(scope):
    make_client()
    response, verifier = authorize(_signed_in(), scope=scope)
    if "code=" not in response.get("Location", ""):
        assert scope != "openid profile email links"
        return  # the scope itself was refused: also fine
    tokens = redeem(Browser(), code_from(response), verifier).json()
    assert "refresh_token" not in tokens
    assert not Token.objects.filter(type=Token.Type.REFRESH_TOKEN).exists()


@pytest.mark.parametrize(
    "redirect",
    [
        "https://app.example/callback/extra",
        "https://app.example/callback?x=1",
        "https://evil.example/callback",
        "http://app.example/callback",
        "https://app.example.evil.example/callback",
        "https://app.example:8443/callback",
        None,
    ],
)
def test_redirect_address_must_match_exactly(redirect):
    make_client()
    response, _ = authorize(_signed_in(), redirect=redirect)
    assert response.status_code == 400  # shown on Argonauth; nothing is sent anywhere
    assert "Location" not in response


def test_localhost_redirect_must_match_its_port_too():
    make_client(redirect="http://localhost:1632/callback")
    browser = _signed_in()
    response, _ = authorize(browser, redirect="http://localhost:9999/callback")
    assert response.status_code == 400
    response, _ = authorize(browser, redirect="http://localhost:1632/callback")
    assert response.status_code == 302


@pytest.mark.parametrize(
    "redirect",
    ["https://*.example/callback", "https://app.example/*", "http://app.example/callback", "app://callback", "https://app.example/cb#frag"],
)
def test_clients_cannot_be_registered_with_wildcard_or_insecure_redirects(redirect):
    with pytest.raises(ValidationError):
        save_client(client_id="bad", name="Bad", redirect_uris=[redirect])
    with pytest.raises(CommandError):
        call_command("client", "save", "bad", "--name", "Bad", "--redirect-uri", redirect)
    assert not Client.objects.exists()


def test_every_client_gets_only_the_authorization_code_grant():
    client = make_client()
    assert client.get_grant_types() == ["authorization_code"]
    assert client.get_response_types() == ["code"]
    assert client.type == Client.Type.CONFIDENTIAL
    assert client.allow_uri_wildcards is False


def test_access_token_in_the_query_string_is_refused():
    from .helpers import sign_in_app

    make_client()
    tokens = sign_in_app(make_user())
    response = Browser().get("/identity/o/api/userinfo", {"access_token": tokens["access_token"]})
    assert response.status_code in (400, 401, 403)


def test_clients_and_tokens_cannot_be_created_or_edited_in_the_admin(rf):
    request = rf.get("/admin/")
    request.user = make_user("root", is_staff=True, is_superuser=True)
    assert not admin.site.is_registered(Token)
    client_admin = admin.site._registry[Client]
    assert not client_admin.has_add_permission(request)
    assert not client_admin.has_change_permission(request)
    assert not client_admin.has_delete_permission(request)


def test_settings_keep_the_optional_provider_features_off(settings):
    assert settings.IDP_OIDC_DCR_ENABLED is False
    assert settings.IDP_OIDC_CIMD_ENABLED is False
    assert settings.IDP_OIDC_INTROSPECTION_ENABLED is False
    assert "allauth.headless" not in settings.INSTALLED_APPS


