"""The Link API (docs/INTEGRATING.md): how Gemp, the wiki and the forum tell
Argonauth "this person proved they own this account", and how any app's server
asks which old accounts a PC account has.

Two credentials on every assertion:
  Authorization: Basic <client id:secret>   which app is speaking
  X-Argonauth-User-Token: <access token>    which person, proving they are present
The system is never in the request: it comes from the client's registration,
so an app can only ever assert links for its own system.
"""
import base64
import json
import math
import uuid

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from allauth.idp.oidc.models import Client, Token

from argonauth.ratelimit import address_key, allow, blocked, client_ip, seconds_left
from accounts import notices
from oidc import clients

from . import services
from .models import ClientProfile, Link
from .systems import PROOFS, SYSTEMS

MAX_BODY = 4096


def _error(status, code, message):
    response = JsonResponse({"error": code, "message": message}, status=status)
    if status == 401:
        response["WWW-Authenticate"] = 'Basic realm="Argonauth Link API"'
    return response


def _refused(retry_after):
    response = _error(429, "rate_limited", "Too many requests.")
    response["Retry-After"] = str(retry_after)
    return response


def _refused_by(scope, key):
    """Refused by the counter (scope, key): come back when it runs out, not a whole period on."""
    return _refused(max(1, math.ceil(seconds_left(scope, key))))


def _authenticate_client(request, needs_system=True):
    """Returns (client, profile, None) or (None, None, error response). `needs_system`:
    the call is about the one system the client speaks for (asserting a link, looking one
    up by that system's ID), so a client that speaks for none is refused.

    Checking a secret is deliberately slow, and every refusal is written to the log. An
    app's right secret, once checked, is remembered while it is in use and always let
    through, and is never refused for what other addresses sent (oidc/clients.py,
    check_secret; Q-02). Anything else from an address that keeps failing to
    authenticate (a missing or mangled header included) is turned away before either: an
    app's own server makes all its calls from one address (GEMP looks a link up at every
    sign-in), so only failures are counted per address, and all calls per client."""
    ip = client_ip(request)
    address = address_key(ip)
    limits = settings.LINK_API_RATE_LIMITS
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, encoded = header.partition(" ")
    try:
        client_id, _, secret = base64.b64decode(encoded, validate=True).decode("utf-8").partition(":")
    except ValueError:  # not base64, not UTF-8, or not even ASCII
        client_id = secret = ""
    client = candidate = None
    if scheme.lower() == "basic" and client_id and secret:
        candidate = clients.lookup(client_id)
        if candidate is not None and candidate.type != Client.Type.CONFIDENTIAL:
            candidate = None
    remembered = candidate is not None and clients.is_remembered(candidate, secret)
    if not remembered and blocked("linkapi-auth", address, *limits["auth_per_ip"]):
        return None, None, _refused_by("linkapi-auth", address)
    if remembered:
        client = candidate
    elif candidate is not None:
        checked = clients.check_secret(candidate, secret, address)
        if checked.retry_after:
            return None, None, _refused(checked.retry_after)
        client = candidate if checked.right else None
    if client is None:
        allow("linkapi-auth", address, *limits["auth_per_ip"])
        # The log names a client only if there is one by that name: what a stranger typed
        # is not written down as who was speaking
        services.record("auth", "invalid_client", actor=candidate.pk if candidate else "", ip=ip)
        return None, None, _error(401, "invalid_client", "Client authentication failed.")
    if not allow("linkapi-client", client.pk, *limits["per_client"]):
        return None, None, _refused_by("linkapi-client", client.pk)
    profile = ClientProfile.objects.filter(client=client).first()
    if needs_system and (not profile or not profile.system):
        services.record("auth", "client_without_system", actor=client.pk, ip=ip)
        return None, None, _error(403, "no_system", "This client is not registered to manage links.")
    return client, profile, None


def _link_json(link):
    return {
        "system": link.system,
        "id": link.external_id,
        "name": link.external_name,
        "proof": link.proof,
        "primary": link.is_primary,
        "sub": str(link.user_id),
        "linked_at": link.linked_at.isoformat(),
        # False once nobody can sign in to the PC account (switched off, erased, or a sign-up
        # never confirmed): an app that still holds a session for it should end that session
        "active": notices.can_sign_in(link.user),
    }


@csrf_exempt
def links(request):
    """One address, two calls: GET asks for an account's links, POST asserts one."""
    return account_links(request) if request.method == "GET" else assert_link(request)


@require_GET
def account_links(request):
    """Which old accounts this PC account has, as far as the asking client may see: what
    userinfo's `links` would say at a sign-in, without the person having to be there.
    For an app told that an account's links changed (accounts/notices.py). A client that
    speaks for no system is answered too: what it may see is not what it may assert."""
    client, _, error = _authenticate_client(request, needs_system=False)
    if error:
        return error
    try:
        sub = str(uuid.UUID(request.GET["sub"]))
    except (KeyError, ValueError):
        return _error(400, "bad_request", "Ask with ?sub=<the account's sub>, as it is in the ID token.")
    from accounts.models import User

    user = User.objects.filter(pk=sub).first()
    found = services.visible_links(client, user) if user else []
    services.record("lookup", "account" if user else "no_account", actor=client.pk, user=user, ip=client_ip(request))
    return JsonResponse({
        "sub": sub,
        # False for an account nobody can sign in to (switched off, erased, or a sign-up never
        # confirmed), and for one that does not exist
        "active": notices.can_sign_in(user),
        "links": [
            {**link.as_claim(), "primary": link.is_primary, "linked_at": link.linked_at.isoformat()} for link in found
        ],
    })


@require_POST
def assert_link(request):
    client, profile, error = _authenticate_client(request)
    if error:
        return error
    ip = client_ip(request)
    system = profile.system
    log = dict(actor=client.pk, system=system, ip=ip)

    # The person: an unexpired access token that Argonauth issued to this same client
    value = request.META.get("HTTP_X_ARGONAUTH_USER_TOKEN", "")
    token = Token.objects.lookup(Token.Type.ACCESS_TOKEN, value) if value else None
    if not token or token.client_id != client.pk or not token.user or not token.user.is_active:
        services.record("assert", "invalid_user_token", **log)
        return _error(401, "invalid_user_token", "X-Argonauth-User-Token is missing, expired or not this client's.")
    user = token.user
    log["user"] = user
    if not allow("linkapi-user", f"{client.pk}:{user.pk}", *settings.LINK_API_RATE_LIMITS["per_user"]):
        return _refused_by("linkapi-user", f"{client.pk}:{user.pk}")

    try:
        if len(request.body) > MAX_BODY:
            raise ValueError
        body = json.loads(request.body)
        external_id, external_name, proof = body["external_id"], body["external_name"], body["proof"]
        if not all(isinstance(v, str) and v.strip() for v in (external_id, external_name, proof)):
            raise ValueError
        if not SYSTEMS[system].is_an_id(external_id) or len(external_name) > 100 or proof not in PROOFS:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        services.record("assert", "bad_request", **log)
        return _error(
            400, "bad_request",
            'Send JSON: {"external_id": "...", "external_name": "...", "proof": "password|session|email|created"}. '
            "external_id is the account's own ID in its plain form: for a numeric ID, digits only, no leading zero.",
        )
    log.update(external_id=external_id, external_name=external_name, proof=proof)

    result = services.create_link(
        user=user, system=system, external_id=external_id, external_name=external_name,
        proof=proof, linked_by=client.pk,
    )
    services.record("assert", result.outcome, **log)
    if result.outcome == services.CREATED:
        return JsonResponse(_link_json(result.link), status=201)
    if result.outcome == services.EXISTS:
        return JsonResponse(_link_json(result.link), status=200)
    if result.outcome == services.CONFLICT:
        # Never says who
        return _error(409, "linked_elsewhere", "That account is already linked to another PC account.")
    if result.outcome == services.PROOF_REFUSED:
        return _error(403, "proof_not_allowed", f"Proof '{proof}' is not accepted for {system}.")
    return _error(422, "over_limit", f"This PC account already has the most {system} links allowed.")


@csrf_exempt
@require_GET
def lookup_link(request, external_id):
    """Is this old account linked, and to which `sub`. For an app's own profile page and admin tools."""
    client, profile, error = _authenticate_client(request)
    if error:
        return error
    if not SYSTEMS[profile.system].is_an_id(external_id):
        return _error(400, "bad_request", "That is not an account ID in its plain form.")
    link = Link.objects.filter(system=profile.system, external_id=external_id).first()
    services.record(
        "lookup", "linked" if link else "not_linked", actor=client.pk, system=profile.system,
        external_id=external_id, user=link.user if link else None, ip=client_ip(request),
    )
    if not link:
        return JsonResponse({"linked": False, "system": profile.system, "id": external_id})
    return JsonResponse({"linked": True, **_link_json(link)})
