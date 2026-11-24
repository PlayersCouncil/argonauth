"""The provider endpoints that are Argonauth's own, or allauth's with a rule tightened.

Everything else in oidc/urls.py is allauth's view, routed by hand so that only
the flows the PC uses exist (mellon-plan 01, "What Is Switched Off").
"""
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from django.conf import settings
from django.core import signing
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from allauth.account.adapter import get_adapter as get_account_adapter
from allauth.account.internal.flows.login import get_authentication_records

from allauth.idp.oidc import views as allauth_views
from allauth.idp.oidc.internal.oauthlib.server import get_server
from allauth.idp.oidc.internal.oauthlib.utils import convert_response, extract_params, respond_html_error
from allauth.idp.oidc.models import Client, Token

from argonauth.ratelimit import address_key, allow, blocked, client_ip

SCOPES_SUPPORTED = ["openid", "profile", "email", "links"]
CLAIMS_SUPPORTED = [
    "sub", "auth_time", "preferred_username", "display_name", "name", "email", "email_verified", "locale", "links",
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
            "prompt_values_supported": ["none", "login"],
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


# --- How recently the person proved who they are --------------------------------------------

def authenticated_at(request):
    """When this browser session last signed in or re-entered a password or code: the
    `auth_time` of an ID token. Whole seconds since 1970."""
    stamps = [record.get("at", 0) for record in get_authentication_records(request, request.user)]
    if stamps:
        return int(max(stamps))
    return int(request.user.last_login.timestamp()) if request.user.last_login else 0


_asked = signing.Signer(salt="argonauth.oidc.prompt-login")
ASKED_AT = "argonauth_asked_at"  # added to an authorization request by this server only


def _reauthenticate(request):
    methods = get_account_adapter().get_reauthentication_methods(request.user)
    if not methods:
        return _refuse(request, "This account has no way to prove it is still you.")
    return HttpResponseRedirect(f"{methods[0]['url']}?{urlencode({'next': request.get_full_path()})}")


def _without(request, *names):
    """The same request with those query parameters taken out, for handing on to allauth."""
    query = request.GET.copy()
    for name in names:
        query.pop(name, None)
    request.GET = query
    request.META["QUERY_STRING"] = query.urlencode()


def _freshness(request):
    """prompt=login, max_age and prompt=none (audit R-12, R-30). Returns a response to send
    instead of carrying on, or None.

    allauth answers prompt=login by sending the person to re-enter their password with
    "come back to the same request, minus prompt=login" as the return address; opening
    that address directly skipped the password. Here the request is stamped with the
    moment it was first seen and comes back to this check unchanged: it goes through
    only once the session has authenticated SINCE that moment. max_age is honoured, which
    allauth ignores. An app that asks for either must still check `auth_time` in the ID
    token (docs/INTEGRATING.md): a browser can always send a request of its own without them.
    """
    prompts = request.GET.get("prompt", "").split()
    signed_in = request.user.is_authenticated
    try:
        asked_at = int(_asked.unsign(request.GET.get(ASKED_AT, "")))
    except (signing.BadSignature, ValueError):
        asked_at = None
    max_age = request.GET.get("max_age", "")
    too_old = signed_in and max_age.isdigit() and time.time() - authenticated_at(request) > int(max_age)
    if "login" in prompts or asked_at is not None or too_old:
        if "none" in prompts:
            return None  # contradictory, or cannot be met silently: allauth answers the app with an error
        if asked_at is None:
            query = request.GET.copy()
            query[ASKED_AT] = _asked.sign(str(int(time.time())))
            return HttpResponseRedirect(f"{request.path}?{query.urlencode()}")
        if signed_in and authenticated_at(request) < asked_at:
            return _reauthenticate(request)
        if signed_in:
            _without(request, ASKED_AT)
        # allauth is not to act on prompt=login itself. Signed out, it sends the person
        # to sign in and back to this request as it arrived (stamp and all), which then passes.
        query = request.GET.copy()
        query.pop("prompt", None)
        rest = [p for p in prompts if p != "login"]
        if rest:
            query["prompt"] = " ".join(rest)
        request.GET = query
        if signed_in:
            request.META["QUERY_STRING"] = query.urlencode()
        return None
    if "none" in prompts and signed_in:
        # "Sign this person in if you can do it without showing anything." Every PC app is
        # registered without a consent page, so for someone signed in that is always
        # possible; allauth said consent_required unless they held a live token already.
        client = Client.objects.filter(pk=request.GET.get("client_id", "")).first()
        if client and client.skip_consent:
            _without(request, "prompt")
    return None


def _remember_auth_time(request, response):
    """Note on the code just issued when its session authenticated, for the ID token."""
    location = response.get("Location", "") if response.status_code == 302 else ""
    code = parse_qs(urlsplit(location).query).get("code")
    if code and request.user.is_authenticated:
        token = Token.objects.lookup(Token.Type.AUTHORIZATION_CODE, code[0])
        if token and isinstance(token.data, dict):
            token.data = {**token.data, "auth_time": authenticated_at(request)}
            token.save(update_fields=["data"])


def authorization(request):
    """allauth's authorization endpoint, with its rules tightened.

    PKCE (S256) is required of every client; allauth asks it only of public
    clients. Once a challenge is stored with the code, the token endpoint
    insists on the matching verifier for any client.

    The redirect address must equal a registered one character for character;
    allauth also accepts extra query parameters, and any port on localhost.

    prompt=login and max_age mean what they say, and every ID token carries
    `auth_time`: see _freshness.
    """
    # The consent form posts back a signed copy of a request that already passed these checks
    is_signed_consent_post = request.method == "POST" and "request" in request.POST
    if not is_signed_consent_post:
        params = request.GET if request.method == "GET" else request.POST
        # Which app, and whether the address is its own, before PKCE: a stale link from an
        # app is told what is actually wrong with it (audit U-38). The person sees plain
        # words; this reason is under "Details" on the page (templates/idp/oidc/error.html).
        client = Client.objects.filter(pk=params.get("client_id", "")).first()
        if client is None:
            return _refuse(request, "No app is registered with this client_id.")
        if params.get("redirect_uri") not in client.get_redirect_uris():
            return _refuse(request, "The redirect address is not one registered for this app.")
        if not params.get("code_challenge") or params.get("code_challenge_method") != "S256":
            return _refuse(
                request, "This server requires PKCE: send code_challenge with code_challenge_method=S256."
            )
        if request.method == "GET":
            instead = _freshness(request)
            if instead is not None:
                return instead
    response = allauth_views.authorization(request)
    _remember_auth_time(request, response)
    return response


def _client_named_in(params):
    """The app a sign-out request says it is from: by client_id, or by the ID token it sent."""
    client_id = params.get("client_id")
    if not client_id and params.get("id_token_hint"):
        try:  # only to find which app is asking: allauth checks the token itself
            audience = jwt.decode(params["id_token_hint"], options={"verify_signature": False}).get("aud")
            client_id = audience if isinstance(audience, str) else None
        except jwt.PyJWTError:
            client_id = None
    return Client.objects.filter(pk=client_id or "").first()


def asking_app(request):
    """The name of the app this page is being shown for, or "": the app whose sign-in
    request the person is on the way to (it rides along as `next`), or the app that sent
    them here to sign out. Pages say it, so that someone arriving from Gemp sees "Gemp"
    (audit U-06). A name only: nothing is decided by it."""
    if request.path == reverse("idp:oidc:logout"):
        client = _client_named_in(request.GET) or _client_named_in(request.POST)
        return client.name if client else ""
    return app_for(request.GET.get("next") or request.POST.get("next") or "")


def app_for(next_url):
    """The name of the app whose sign-in request `next_url` is, or ""."""
    onward = urlsplit(next_url or "")
    if onward.path != reverse("idp:oidc:authorization") or onward.netloc:
        return ""
    client = Client.objects.filter(pk=(parse_qs(onward.query).get("client_id") or [""])[0]).first()
    return client.name if client else ""


def logout(request):
    """allauth's sign-out endpoint, sending people back only to an address the app registered.

    allauth's own rule is looser: the registered address with anything added to its query
    string, and, for an app that registered none, any address at all on the app's site
    (audit R-28). Here the address must equal a registered one character for character.
    One that does not is refused on a page of this site, as an address on another site
    always was: nobody is signed out and nobody is sent anywhere.
    """
    for params in (request.GET, request.POST):
        wanted = params.get("post_logout_redirect_uri")
        if not wanted:
            continue
        client = _client_named_in(params)
        if client is None or wanted not in client.get_post_logout_redirect_uris():
            return _refuse(request, "post_logout_redirect_uri is not an address registered for this app.")
    return allauth_views.logout(request)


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
        # A code is not honoured for an account disabled since it was issued (allauth checks
        # only that the code has an account)
        code = Token.objects.lookup(Token.Type.AUTHORIZATION_CODE, request.POST.get("code", ""))
        if code is not None and code.user is not None and not code.user.is_active:
            return JsonResponse({"error": "invalid_grant"}, status=400)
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
