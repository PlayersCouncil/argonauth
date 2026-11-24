"""The provider endpoints that are Argonauth's own, or allauth's with a rule tightened.

Everything else in oidc/urls.py is allauth's view, routed by hand so that only
the flows the PC uses exist (mellon-plan 01, "What Is Switched Off").
"""
from django.conf import settings
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from allauth.idp.oidc import views as allauth_views
from allauth.idp.oidc.internal.oauthlib.server import get_server
from allauth.idp.oidc.internal.oauthlib.utils import convert_response, extract_params, respond_html_error
from allauth.idp.oidc.models import Client

from argonauth.ratelimit import address_key, allow, blocked, client_ip

SCOPES_SUPPORTED = ["openid", "profile", "email", "links"]
CLAIMS_SUPPORTED = [
    "sub", "preferred_username", "display_name", "name", "email", "email_verified", "locale", "links",
]


def _url(name):
    return settings.SITE_URL + reverse(f"idp:oidc:{name}")


@require_GET
def configuration(request):
    """The discovery document: exactly what is switched on, built from the fixed site address."""
    response = JsonResponse(
        {
            "issuer": settings.SITE_URL,
            "authorization_endpoint": _url("authorization"),
            "token_endpoint": _url("token"),
            "userinfo_endpoint": _url("userinfo"),
            "end_session_endpoint": _url("logout"),
            "jwks_uri": _url("jwks"),
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "scopes_supported": SCOPES_SUPPORTED,
            "claims_supported": CLAIMS_SUPPORTED,
        }
    )
    response["Access-Control-Allow-Origin"] = "*"
    return response


class _Refused(Exception):
    """Shown to the person on Argonauth; never sent to the app's redirect address."""

    error = "invalid_request"

    def __init__(self, description):
        self.description = description


def _refuse(request, description):
    response = respond_html_error(request, error=_Refused(description))
    response.status_code = 400
    return response


def authorization(request):
    """allauth's authorization endpoint, with two rules tightened.

    PKCE (S256) is required of every client; allauth asks it only of public
    clients. Once a challenge is stored with the code, the token endpoint
    insists on the matching verifier for any client.

    The redirect address must equal a registered one character for character;
    allauth also accepts extra query parameters, and any port on localhost.
    """
    # The consent form posts back a signed copy of a request that already passed these checks
    is_signed_consent_post = request.method == "POST" and "request" in request.POST
    if not is_signed_consent_post:
        params = request.GET if request.method == "GET" else request.POST
        if not params.get("code_challenge") or params.get("code_challenge_method") != "S256":
            return _refuse(
                request, "This server requires PKCE: send code_challenge with code_challenge_method=S256."
            )
        client = Client.objects.filter(pk=params.get("client_id", "")).first()
        if client and params.get("redirect_uri") not in client.get_redirect_uris():
            return _refuse(request, "The redirect address is not one registered for this app.")
    return allauth_views.authorization(request)


class TokenView(allauth_views.TokenView):
    """allauth's token endpoint, issuing access and ID tokens only.

    Apps keep their own sessions and never come back, so there is nothing for
    a refresh token to do. allauth's server would issue one with every code
    (it could not be redeemed, as no client has that grant, but it would be
    stored); here the code grants are told not to.
    """

    def post(self, request):
        if request.POST.get("grant_type") != Client.GrantType.AUTHORIZATION_CODE:
            return JsonResponse({"error": "unsupported_grant_type"}, status=400)
        # Each wrong client secret costs a slow password hash, and client IDs are public.
        # An address that keeps getting it wrong is refused before the next hash (audit
        # R-01). Right secrets are never counted: an app's server redeems every code from
        # one address.
        address = address_key(client_ip(request))
        limit = settings.TOKEN_CLIENT_AUTH_FAILURES
        if blocked("token-auth", address, *limit):
            return JsonResponse({"error": "slow_down", "error_description": "Too many failed requests."}, status=429)
        response = super().post(request)
        if response.status_code == 401:
            allow("token-auth", address, *limit)
        return response

    def _create_token_response(self, request, *, user=None, data=None):
        server = get_server()
        server.auth_grant.refresh_token = False
        server.openid_connect_auth.proxy_target.refresh_token = False
        return convert_response(*server.create_token_response(*extract_params(request)))


token = TokenView.as_view()
