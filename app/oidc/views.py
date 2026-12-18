"""The provider endpoints that are Argonauth's own, or allauth's with a rule tightened.

Everything else in oidc/urls.py is allauth's view, routed by hand so that only
the flows the PC uses exist.
"""
import hashlib
import re
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.views.decorators.http import require_GET

from allauth.account.adapter import get_adapter as get_account_adapter
from allauth.account.internal.flows.logout import logout as sign_out_here
from allauth.core.internal.httpkit import add_query_params, extract_basic_auth

from allauth.idp.oidc import views as allauth_views
from allauth.idp.oidc.adapter import get_adapter as get_oidc_adapter
from allauth.idp.oidc.internal.oauthlib.server import get_server
from allauth.idp.oidc.internal.oauthlib.utils import (
    convert_response, extract_params, get_validator_context, respond_html_error,
)
from allauth.idp.oidc.internal.tokens import decode_jwt_token
from allauth.idp.oidc.models import Client, Token

from argonauth.ratelimit import address_key, client_ip

from . import clients, freshness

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
    """When this browser session last signed in or re-entered a password or code (the
    `auth_time` of an ID token), or None when this session cannot say: oidc/freshness.py."""
    return freshness.signed_in_at(request)


# prompt=login and max_age: the request is marked with a one-time reference to "asked at
# this moment", kept in this browser's session together with a digest of the request
# (S-05, N-RE-03). Another browser's mark, a mark used once already, or a mark moved to a
# different request is unknown here and starts the asking over.
ASKED_AT = "argonauth_asked_at"  # added to an authorization request by this server only
_ASKED_SESSION_KEY = "argonauth_asked"
_ASKED_FOR = 30 * 60  # seconds a mark stays good while the person signs in
_ASKED_KEPT = 5  # marks one session keeps at once (several tabs)


def _digest(request):
    rest = sorted((k, v) for k, values in request.GET.lists() if k != ASKED_AT for v in values)
    return hashlib.sha256(urlencode(rest).encode()).hexdigest()


def _asked_since(request):
    """The moment this exact request was first seen in this browser, or None."""
    mark = request.GET.get(ASKED_AT, "")
    entry = request.session.get(_ASKED_SESSION_KEY, {}).get(mark) if mark else None
    if not isinstance(entry, dict) or entry.get("request") != _digest(request):
        return None
    if time.time() - entry.get("at", 0) > _ASKED_FOR:
        return None
    return int(entry["at"])


def _ask_from_now(request):
    """The same request, marked "asked at" now."""
    marks = dict(request.session.get(_ASKED_SESSION_KEY, {}))
    now = int(time.time())
    marks = {m: e for m, e in marks.items() if isinstance(e, dict) and now - e.get("at", 0) <= _ASKED_FOR}
    mark = secrets.token_urlsafe(16)
    marks[mark] = {"at": now, "request": _digest(request)}
    request.session[_ASKED_SESSION_KEY] = dict(sorted(marks.items(), key=lambda kv: kv[1]["at"])[-_ASKED_KEPT:])
    query = request.GET.copy()
    query[ASKED_AT] = mark
    return HttpResponseRedirect(f"{request.path}?{query.urlencode()}")


def _forget_mark(request):
    marks = dict(request.session.get(_ASKED_SESSION_KEY, {}))
    if marks.pop(request.GET.get(ASKED_AT, ""), None) is not None:
        request.session[_ASKED_SESSION_KEY] = marks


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


def _tell_app(params, error, description):
    """An error answer to the app, at its own (already checked) redirect address."""
    answer = {"error": error, "error_description": description}
    if params.get("state"):
        answer["state"] = params["state"]
    uri = params["redirect_uri"]
    if params.get("response_mode") == "fragment":
        return _ToApp(f"{uri}#{urlencode(answer)}")
    return _ToApp(add_query_params(uri, answer))


class _ToApp(HttpResponse):
    """A redirect to a registered address, which may be an app's own scheme (as allauth's)."""

    def __init__(self, location):
        super().__init__(status=302)
        self["Location"] = location


# max_age is whole seconds in plain ASCII digits; anything else is refused to the app rather
# than ignored (Q-19: `isdigit()` is true for "²", which `int()` then cannot read). Ten digits
# is more than three hundred years.
_MAX_AGE = re.compile(r"[0-9]{1,10}")


def _max_age(params):
    """The request's max_age in seconds, or None when it has none. Call only on a request
    that passed _max_age_is_readable. (OIDC Core 3.1.2.1: an empty value is no value.)"""
    value = params.get("max_age", "")
    return int(value) if _MAX_AGE.fullmatch(value) else None


def _max_age_is_readable(params):
    return params.get("max_age", "") == "" or _MAX_AGE.fullmatch(params.get("max_age")) is not None


def _freshness(request):
    """prompt=login, max_age and prompt=none (audit R-12, R-30; S-05). Returns a response
    to send instead of carrying on, or None.

    allauth answers prompt=login by sending the person to re-enter their password with
    "come back to the same request, minus prompt=login" as the return address; opening
    that address directly skipped the password. Here the request is marked with the
    moment it was first seen (_ask_from_now) and comes back to this check unchanged: it
    goes through only once this session has authenticated SINCE that moment, and the mark
    then dies. max_age is honoured, which allauth ignores. A session that cannot say when
    it signed in is always asked. An app that asks for either must still check `auth_time`
    in the ID token (docs/INTEGRATING.md): a browser can always send a request of its own
    without them.
    """
    prompts = request.GET.get("prompt", "").split()
    signed_in = request.user.is_authenticated
    at = authenticated_at(request) if signed_in else None
    max_age = _max_age(request.GET)
    too_old = signed_in and max_age is not None and (at is None or time.time() - at > max_age)
    if "none" in prompts:
        # OIDC Core 3.1.2.1: "none" with any other value is an error; and "none" means
        # nothing may be shown, so a sign-in that would have to be asked for is not given
        if len(prompts) > 1:
            return _tell_app(request.GET, "invalid_request", "prompt=none cannot be combined with other values.")
        if too_old:
            return _tell_app(request.GET, "login_required", "The person must sign in again.")
        if signed_in:
            # "Sign this person in if you can do it without showing anything." Every PC app is
            # registered without a consent page, so for someone signed in that is always
            # possible; allauth said consent_required unless they held a live token already.
            client = clients.lookup(request.GET.get("client_id", ""))
            if client and client.skip_consent:
                _without(request, "prompt", ASKED_AT)
        return None
    if "login" in prompts or ASKED_AT in request.GET or too_old:
        asked_at = _asked_since(request)
        if asked_at is None:
            return _ask_from_now(request)
        if signed_in and (at is None or at < asked_at):
            return _reauthenticate(request)
        if signed_in:
            _forget_mark(request)
            _without(request, ASKED_AT)
        # allauth is not to act on prompt=login itself. Signed out, it sends the person
        # to sign in and back to this request as it arrived (mark and all), which then passes.
        query = request.GET.copy()
        query.pop("prompt", None)
        rest = [p for p in prompts if p != "login"]
        if rest:
            query["prompt"] = " ".join(rest)
        request.GET = query
        if signed_in:
            request.META["QUERY_STRING"] = query.urlencode()
        return None
    return None


def _remember_auth_time(request, response):
    """Note on the code just issued when its session authenticated, for the ID token. The
    code is in the redirect's query string or, with response_mode=fragment, after the '#'
    (the only two places oauthlib puts it). A session that cannot say when it signed in
    gets nothing noted, and its ID token has no `auth_time`."""
    location = response.get("Location", "") if response.status_code == 302 else ""
    parts = urlsplit(location)
    code = parse_qs(parts.query).get("code") or parse_qs(parts.fragment).get("code")
    at = authenticated_at(request) if request.user.is_authenticated else None
    if code and at is not None:
        token = Token.objects.lookup(Token.Type.AUTHORIZATION_CODE, code[0])
        if token and isinstance(token.data, dict):
            token.data = {**token.data, "auth_time": at}
            token.save(update_fields=["data"])


# --- Someone already signed in here is asked whose sign-in this is ----------------------------
# A PC account session lasts six months, and more than one person may use one machine. An
# app's Sign In that came straight back as whoever was signed in here last was too easy to
# go through without noticing whose account it was (Ketura, 2026-12-18). So a browser that
# is already signed in is shown the app and the account, and asked: Proceed, or Use A
# Different Account, which signs this browser out of the PC account and goes to the
# sign-in page, on the way to the same request.
#
# Two kinds of request are not asked:
#  - prompt=none, which may show nothing: an app renewing a session it already holds for
#    the person. (An app that wants nobody asked therefore says so, and must be ready for
#    `login_required`.)
#  - the first trip to an app by a browser that has only just proved who it is (within
#    CARRIED_FOR seconds): someone sent here signed out, who signed in or registered on
#    the way; someone who re-entered a password for prompt=login or max_age; someone who
#    chose Use A Different Account and signed in. They have just said who they are. That
#    proof carries one trip: the next app, or the same app again, asks.
# A session that cannot say when it signed in is always asked.
#
# This is a courtesy to the person, not a check an app can lean on: a browser can always
# be sent with prompt=none. An app that must know the person is present asks for
# prompt=login and checks `auth_time` (docs/INTEGRATING.md).
ANSWER = "argonauth_answer"  # the page's two buttons
PROCEED, DIFFERENT_ACCOUNT = "proceed", "different-account"
ACCOUNT_SHOWN = "argonauth_account"  # the account the page named, sent back with the answer
CARRIED_FOR = 2 * 60  # seconds a sign-in carries its browser into one app unasked
_PROCEED_FOR = 10 * 60  # seconds a Proceed stays good: it is used at once, on the redirect back


# "This sign-in has made its one trip" and "this browser pressed Proceed for this request"
# are each kept in the cache, under a digest that only this browser's session key leads to,
# and each lasts no longer than it could matter. Not in the session: a session is saved
# whole by every request, so a page's request still in flight when the app's request came
# through wrote the session back as it had read it, and the note was gone (the next app was
# then not asked either). cache.add and cache.delete each succeed for one caller only.
def _note(request, kind, *what):
    mark = salted_hmac(f"argonauth.whose-sign-in.{kind}", "\0".join([request.session.session_key or "", *what]))
    return f"argonauth:whose-sign-in:{kind}:{mark.hexdigest()}"


def _pressed_proceed(request, digest, user):
    """Did this browser, signed in as `user`, press Proceed for this request? Used once."""
    return bool(cache.delete(_note(request, "proceed", digest, str(user.pk))))


def _just_signed_in(request):
    """Is this the first trip to an app since this browser proved, moments ago, who it is?
    If so that trip is now made."""
    at = authenticated_at(request)
    if at is None or time.time() - at > CARRIED_FOR:
        return False
    return cache.add(_note(request, "carried", str(at)), 1, CARRIED_FOR)


def _whose_sign_in(request, client, here, digest):
    """The page that asks, or None when this request is not asked (above). `here` is the
    request as it arrived and `digest` its digest: both from before _freshness took
    anything out of it."""
    user = request.user
    if not user.is_authenticated:
        return None  # allauth sends them to sign in, and back to this request
    if _pressed_proceed(request, digest, user) or _just_signed_in(request):
        return None
    name = user.display_name
    if name and name != user.username:
        name = f"{name} ({user.username})"
    return render(
        request, "idp/oidc/sign_in_as.html",
        {"app": client.name, "name": name or user.username, "account": str(user.pk), "here": here},
    )


def _answered(request, here, digest):
    """One of the page's two buttons. Each sends the browser on to a GET, which is judged
    afresh: the answer itself signs nobody in to anything."""
    user = request.user
    answer = request.POST.get(ANSWER)
    if not user.is_authenticated or request.POST.get(ACCOUNT_SHOWN) != str(user.pk):
        # Not the account the page named (signed out, or signed in as someone else, in
        # another tab since): nothing is taken as answered, and the request starts over
        return HttpResponseRedirect(here)
    if answer == PROCEED:
        cache.set(_note(request, "proceed", digest, str(user.pk)), 1, _PROCEED_FOR)
    elif answer == DIFFERENT_ACCOUNT:
        # The site's own sign-out, of this browser only. The sign-in page then leads back
        # to this request, where whoever signs in has just signed in and is not asked.
        sign_out_here(request)
        return HttpResponseRedirect(f"{reverse('account_login')}?{urlencode({'next': here})}")
    return HttpResponseRedirect(here)


# Parameters this server does not offer, refused rather than ignored (A-08): a request
# object (OIDC Core 6.1, 6.2) would carry the real parameters, and an app relying on it
# would be signed in on other terms than it asked for; and no app here names a resource
# server, so any `resource` (RFC 8707) is one this server does not know.
_NOT_OFFERED = {
    "request": ("request_not_supported", "Request objects are not supported."),
    "request_uri": ("request_uri_not_supported", "request_uri is not supported."),
    "resource": ("invalid_target", "No resource indicators are offered here."),
}


def authorization(request):
    """allauth's authorization endpoint, with its rules tightened.

    PKCE (S256) is required of every client; allauth asks it only of public
    clients. Once a challenge is stored with the code, the token endpoint
    insists on the matching verifier for any client.

    The redirect address must equal a registered one character for character;
    allauth also accepts extra query parameters, and any port on localhost.

    prompt=login and max_age mean what they say, and every ID token carries this
    session's own `auth_time` when it has one: see _freshness.

    `request`, `request_uri` and `resource` are refused (_NOT_OFFERED).

    Someone already signed in here is asked whose sign-in this is before the app is
    signed in as them: see _whose_sign_in.
    """
    # The consent form posts back a signed copy of a request that already passed these checks
    is_signed_consent_post = request.method == "POST" and "request" in request.POST
    # An answer from the "Sign in to GEMP as Frodo?" page, posted to the request it asked about
    is_answer = request.method == "POST" and ANSWER in request.POST
    if not is_signed_consent_post:
        params = request.GET if request.method == "GET" or is_answer else request.POST
        # Which app, and whether the address is its own, before PKCE: a stale link from an
        # app is told what is actually wrong with it (audit U-38). The person sees plain
        # words; this reason is under "Details" on the page (templates/idp/oidc/error.html).
        client = clients.lookup(params.get("client_id", ""))
        if client is None:
            return _refuse(request, "No app is registered with this client_id.")
        if params.get("redirect_uri") not in client.get_redirect_uris():
            return _refuse(request, "The redirect address is not one registered for this app.")
        if not params.get("code_challenge") or params.get("code_challenge_method") != "S256":
            return _refuse(
                request, "This server requires PKCE: send code_challenge with code_challenge_method=S256."
            )
        for name, (error, description) in _NOT_OFFERED.items():
            if name in params:
                return _tell_app(params, error, description)
        if not _max_age_is_readable(params):
            return _tell_app(params, "invalid_request", "max_age must be a whole number of seconds, in digits 0 to 9.")
        # The request as it arrived: _freshness takes out of it what allauth is not to act on
        here, digest = request.get_full_path(), _digest(request)
        if is_answer:
            return _answered(request, here, digest)
        if request.method == "GET":
            silent = "none" in request.GET.get("prompt", "").split()
            instead = _freshness(request)
            if instead is None and not silent:
                instead = _whose_sign_in(request, client, here, digest)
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
    return clients.lookup(client_id or "")


def _app_that_signed_out(request, params):
    """The app that really signed this person out: one holding an ID token this server issued
    to it, about the person signed in here. A client_id alone proves nothing, since anyone can
    write that link (S-11); nor does anyone else's token, which any person signed in to an app
    has (N3-T4-04). With their own token allauth signs the person out at once, so the page that
    names the app is in practice only the answer to its own form."""
    hint = decode_jwt_token(params.get("id_token_hint", ""), verify_exp=False, verify_iss=True)
    audience = hint.get("aud") if hint else None
    if not isinstance(audience, str) or (params.get("client_id") or audience) != audience:
        return None
    client = clients.lookup(audience)
    if client is None or not request.user.is_authenticated or not isinstance(hint.get("sub"), str):
        return None
    person = get_oidc_adapter().get_user_by_sub(client, hint["sub"])
    return client if person is not None and person.pk == request.user.pk else None


def asking_app(request):
    """The name of the app this page is being shown for, or "": the app whose sign-in
    request the person is on the way to (it rides along as `next`), or the app that sent
    them here to sign out, if it proved it did. Pages say it, so that someone arriving from
    GEMP sees "GEMP" (audit U-06). A name only: nothing is decided by it."""
    if request.path == reverse("idp:oidc:logout"):
        client = _app_that_signed_out(request, request.GET) or _app_that_signed_out(request, request.POST)
        return client.name if client else ""
    return app_for(request.GET.get("next") or request.POST.get("next") or "")


def app_for(next_url):
    """The name of the app whose sign-in request `next_url` is, or ""."""
    onward = urlsplit(next_url or "")
    if onward.path != reverse("idp:oidc:authorization") or onward.netloc:
        return ""
    client = clients.lookup((parse_qs(onward.query).get("client_id") or [""])[0])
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


TOKEN_CHALLENGE = 'Basic realm="PC Account", charset="UTF-8"'


def too_many_secret_checks(retry_after, busy=False):
    """The token endpoint's answer when this address has sent this app too many wrong secrets
    to check another now, or (`busy`) when every slot for checking app secrets is taken (W-15).
    RFC 6749 5.2 has no error code for "not now": `invalid_request` is the one that does not
    claim the secret, the code or the scope is wrong, and status 429 with Retry-After (RFC
    6585) says what to do. docs/INTEGRATING.md, "Limits"."""
    if busy:
        description = f"Too many client secrets are being checked at the moment. Try again in {retry_after} seconds."
    else:
        description = f"Too many wrong client secrets from this address. Try again in {retry_after} seconds."
    response = JsonResponse({"error": "invalid_request", "error_description": description}, status=429)
    response["Retry-After"] = str(retry_after)
    return response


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
        if "resource" in request.POST:
            return JsonResponse({"error": "invalid_target", "error_description": _NOT_OFFERED["resource"][1]}, status=400)
        # A code is not honoured for an account disabled since it was issued (allauth checks
        # only that the code has an account)
        code = Token.objects.lookup(Token.Type.AUTHORIZATION_CODE, request.POST.get("code", ""))
        if code is not None and code.user is not None and not code.user.is_active:
            return JsonResponse({"error": "invalid_grant"}, status=400)
        refused = self._check_client(request)
        if refused is not None:
            return refused
        response = super().post(request)
        if response.status_code == 200 and code is not None and code.user_id is not None:
            # A sign-in to this app has completed: from now on its site is told when the
            # account changes (accounts/notices.py; Ketura's Decision 11)
            from accounts import notices

            notices.signed_in(code.user_id, code.client_id)
        if response.status_code == 401:
            # oauthlib challenges with Bearer, the scheme for calling an API with an access
            # token. Here the client authenticates with Basic (or its secret in the body), and
            # RFC 6749 5.2 has the 401 name the scheme the client used, or could have used.
            response["WWW-Authenticate"] = TOKEN_CHALLENGE
        return response

    def _check_client(self, request):
        """The app's secret, checked here once and limited before the slow hash, by the
        same rule as the Link API (clients.check_secret): a right secret is never refused
        for anything another app or address did, and wrong ones are counted per app and
        address and per app (audit R-01; S-10, S-16, Q-02). allauth then reads the answer from
        its own per-request list of clients instead of hashing again, and that list holds
        only a client whose ID matches exactly (S-19). Returns a response to send instead,
        or None."""
        client_id, secret = extract_basic_auth(request.headers)
        if not client_id and not secret:
            client_id, secret = request.POST.get("client_id"), request.POST.get("client_secret")
        if not isinstance(client_id, str) or not client_id:
            return None  # allauth refuses it: no client, nothing to hash
        client = clients.lookup(client_id)
        get_validator_context().clients[client_id] = client
        if client is None or not secret:
            return None
        checked = clients.check_secret(client, secret, address_key(client_ip(request)))
        if checked.retry_after:
            return too_many_secret_checks(checked.retry_after, busy=checked.busy)
        right = checked.right
        client.check_secret = lambda offered: right and offered == secret
        return None

    def _create_token_response(self, request, *, user=None, data=None):
        server = get_server()
        server.auth_grant.refresh_token = False
        server.openid_connect_auth.proxy_target.refresh_token = False
        return convert_response(*server.create_token_response(*extract_params(request)))


token = TokenView.as_view()
