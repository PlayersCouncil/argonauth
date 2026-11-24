"""The Link API (mellon-plan 02): how Gemp, the wiki and the forum tell
Argonauth "this person proved they own this account".

Two credentials on every assertion:
  Authorization: Basic <client id:secret>   which app is speaking
  X-Argonauth-User-Token: <access token>    which person, proving they are present
The system is never in the request: it comes from the client's registration,
so an app can only ever assert links for its own system.
"""
import base64
import binascii
import json
import time

from django.conf import settings
from django.http import JsonResponse
from django.utils.crypto import salted_hmac
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from allauth.idp.oidc.models import Client, Token

from argonauth.ratelimit import allow, blocked, client_ip

from . import services
from .models import ClientProfile, Link
from .systems import PROOFS

MAX_BODY = 4096


def _error(status, code, message):
    response = JsonResponse({"error": code, "message": message}, status=status)
    if status == 401:
        response["WWW-Authenticate"] = 'Basic realm="Argonauth Link API"'
    return response


# Checking a client secret means running a deliberately slow password hash: about a tenth
# of a second. Gemp makes a call at every sign-in (mellon-plan 08, request 7), so a secret
# that has just been checked and found right is remembered for a few minutes: in this
# process's memory only, and as a keyed digest, never the secret. The digest covers the
# stored hash too, so rotating a client's secret forgets the old one at once.
_RIGHT_FOR = 300  # seconds
_right_until = {}


def _secret_is_right(client, secret):
    mark = salted_hmac("argonauth.linkapi.client", f"{client.pk}\0{client.secret}\0{secret}").hexdigest()
    now = time.monotonic()
    if _right_until.get(mark, 0) > now:
        return True
    if not client.check_secret(secret):
        return False
    for old in [m for m, until in _right_until.items() if until <= now]:
        del _right_until[old]
    _right_until[mark] = now + _RIGHT_FOR
    return True


def _authenticate_client(request):
    """Returns (client, profile, None) or (None, None, error response)."""
    ip = client_ip(request)
    limits = settings.LINK_API_RATE_LIMITS
    unauthorized = _error(401, "invalid_client", "Client authentication failed.")
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, encoded = header.partition(" ")
    try:
        client_id, _, secret = base64.b64decode(encoded, validate=True).decode("utf-8").partition(":")
    except (binascii.Error, UnicodeDecodeError):
        client_id = secret = ""
    client = None
    if scheme.lower() == "basic" and client_id and secret:
        # Checking a secret is deliberately slow; an address that keeps guessing wrong is
        # turned away before the check. Only wrong secrets are counted: an app's own server
        # makes all its calls from one address (Gemp looks a link up at every sign-in), and
        # its limit is the per-client one below.
        if blocked("linkapi-auth", ip, *limits["auth_per_ip"]):
            return None, None, _error(429, "rate_limited", "Too many requests.")
        candidate = Client.objects.filter(pk=client_id, type=Client.Type.CONFIDENTIAL).first()
        if candidate and _secret_is_right(candidate, secret):
            client = candidate
        else:
            allow("linkapi-auth", ip, *limits["auth_per_ip"])
    if client is None:
        services.record("auth", "invalid_client", actor=client_id, ip=ip)
        return None, None, unauthorized
    if not allow("linkapi-client", client.pk, *limits["per_client"]):
        return None, None, _error(429, "rate_limited", "Too many requests.")
    profile = ClientProfile.objects.filter(client=client).first()
    if not profile or not profile.system:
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
    }


@csrf_exempt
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
        return _error(429, "rate_limited", "Too many requests.")

    try:
        if len(request.body) > MAX_BODY:
            raise ValueError
        body = json.loads(request.body)
        external_id, external_name, proof = body["external_id"], body["external_name"], body["proof"]
        if not all(isinstance(v, str) and v.strip() for v in (external_id, external_name, proof)):
            raise ValueError
        if len(external_id) > 64 or len(external_name) > 100 or proof not in PROOFS:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        services.record("assert", "bad_request", **log)
        return _error(
            400, "bad_request",
            'Send JSON: {"external_id": "...", "external_name": "...", "proof": "password|session|email|created"}.',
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
        return _error(409, "linked_elsewhere", "That account is already linked to another Argonauth account.")
    if result.outcome == services.PROOF_REFUSED:
        return _error(403, "proof_not_allowed", f"Proof '{proof}' is not accepted for {system}.")
    return _error(422, "over_limit", f"This Argonauth account already has the most {system} links allowed.")


@csrf_exempt
@require_GET
def lookup_link(request, external_id):
    """Is this old account linked, and to which `sub`. For an app's own profile page and admin tools."""
    client, profile, error = _authenticate_client(request)
    if error:
        return error
    link = Link.objects.filter(system=profile.system, external_id=external_id).first()
    services.record(
        "lookup", "linked" if link else "not_linked", actor=client.pk, system=profile.system,
        external_id=external_id, user=link.user if link else None, ip=client_ip(request),
    )
    if not link:
        return JsonResponse({"linked": False, "system": profile.system, "id": external_id})
    return JsonResponse({"linked": True, **_link_json(link)})
