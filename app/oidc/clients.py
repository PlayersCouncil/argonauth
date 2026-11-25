"""Creating and changing the apps that may sign people in. The only way in:
`manage.py client` (and `seed_dev` locally) call these; the admin cannot."""
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.crypto import salted_hmac

from allauth.idp.oidc.models import Client

from links.models import ClientProfile
from links.systems import SYSTEMS, VISIBLE_ALL, VISIBLE_PRIMARY

SCOPES = ["openid", "profile", "email", "links"]
LOCAL_HOSTS = {"localhost", "127.0.0.1"}


def lookup(client_id):
    """The client whose ID is exactly `client_id`, or None. MariaDB's collation would also
    match `GEMP`, `gemp ` and `gémp` to `gemp`, where SQLite (the tests) matches nothing:
    the stored ID is compared again here so that both behave alike (S-19)."""
    if not client_id or not isinstance(client_id, str):
        return None
    client = Client.objects.filter(pk=client_id).first()
    return client if client is not None and client.pk == client_id else None


# --- Checking an app's secret --------------------------------------------------------------
# A client secret is stored as a deliberately slow password hash: checking one costs about
# a tenth of a second and 100 MiB, and client IDs are public. So:
#  - a secret just found right is remembered (as a keyed digest, never the secret) in the
#    shared cache, and is let through without hashing or counting while remembered. The
#    digest covers the stored hash, so rotating a client's secret forgets the old one at once.
#    An app's right secret is therefore never refused for what others have done, as long as
#    it has been used once within RIGHT_FOR (an app signing people in does that constantly);
#  - every other check is counted BEFORE hashing, for this client from this address and for
#    this client from everywhere (S-16): a burst cannot run more hashes than the limit, and
#    neither can many addresses together. Counting per client and address means one app on
#    a server with a stale secret uses up only its own allowance there, never another app's
#    (S-10).
RIGHT_FOR = 60 * 60  # seconds


@dataclass(frozen=True)
class SecretCheck:
    right: bool
    retry_after: int = 0  # more than 0: not checked at all; too many checks, try again then


def _remembered(client, secret):
    mark = salted_hmac("argonauth.client-secret", f"{client.pk}\0{client.secret}\0{secret}").hexdigest()
    return f"argonauth:client-secret:{mark}"


def is_remembered(client, secret):
    """Was `secret` found to be `client`'s secret within the last RIGHT_FOR seconds? (No hash.)"""
    return bool(secret) and bool(cache.get(_remembered(client, secret)))


def check_secret(client, secret, address):
    """Is `secret` the secret of `client`, asked from `address` (ratelimit.address_key)?"""
    from argonauth.ratelimit import allow

    if is_remembered(client, secret):
        return SecretCheck(True)
    limits = settings.CLIENT_SECRET_CHECKS
    for scope, who, (limit, period) in (
        ("client-secret-address", f"{client.pk}\0{address}", limits["per_address"]),
        ("client-secret-client", client.pk, limits["per_client"]),
    ):
        if not allow(scope, who, limit, period):
            return SecretCheck(False, retry_after=period)
    if not client.check_secret(secret):
        return SecretCheck(False)
    cache.set(_remembered(client, secret), True, RIGHT_FOR)
    return SecretCheck(True)


def check_redirect_uri(uri):
    parts = urlsplit(uri)
    if "*" in uri or parts.fragment or not parts.hostname:
        raise ValidationError(f"Redirect address must be exact, with no wildcard or fragment: {uri}")
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOCAL_HOSTS):
        raise ValidationError(f"Redirect address must be https (http only for localhost): {uri}")


def parse_visible(items):
    """["gemp", "tlhh", "gemp:primary"] -> {"gemp": "primary", "tlhh": "all"}"""
    visible = {}
    for item in items:
        system, _, mode = item.partition(":")
        mode = mode or VISIBLE_ALL
        if system not in SYSTEMS or mode not in (VISIBLE_ALL, VISIBLE_PRIMARY):
            raise ValidationError(f"Not understood: {item}. Use a system name, optionally with :primary.")
        visible[system] = mode
    return visible


@transaction.atomic
def save_client(*, client_id, name, redirect_uris, system=None, visible=None, post_logout_uris=None, secret=None):
    """Create a client, or change an existing one's settings.

    `system`, `visible` and `post_logout_uris` left as None are kept as they are on an
    existing client (and are empty on a new one): saving a client again to change one
    thing does not wipe the others (audit R-12). Its secret is kept unless given.

    Returns (client, plaintext secret or None). The secret is stored hashed and
    cannot be shown again.
    """
    if not redirect_uris:
        raise ValidationError("At least one redirect address is needed.")
    client = Client.objects.filter(pk=client_id).first()
    if client is not None and client.pk != client_id:
        # MariaDB matches IDs ignoring case and accents: this would change that other client
        raise ValidationError(f"There is already a client {client.pk!r}; IDs must differ by more than case or accents.")
    existing = ClientProfile.objects.filter(client=client).first() if client else None
    if post_logout_uris is None:
        post_logout_uris = client.get_post_logout_redirect_uris() if client else []
    if system is None:
        system = existing.system if existing else ""
    if visible is None:
        visible = existing.visible_systems if existing else {}
    for uri in [*redirect_uris, *post_logout_uris]:
        check_redirect_uri(uri)
    if system and system not in SYSTEMS:
        raise ValidationError(f"Unknown system: {system}")

    new_secret = secret
    if client is None:
        client = Client(id=client_id)
        new_secret = new_secret or secrets.token_urlsafe(48)
    client.name = name
    # Fixed for every client: the one flow Argonauth offers
    client.type = Client.Type.CONFIDENTIAL
    client.set_grant_types([Client.GrantType.AUTHORIZATION_CODE])
    client.set_response_types([Client.ResponseType.CODE])
    client.allow_uri_wildcards = False
    client.cors_origins = ""
    client.skip_consent = True  # the PC's own apps: no "allow this app?" page
    client.set_scopes(SCOPES if visible else [s for s in SCOPES if s != "links"])
    client.set_default_scopes(["openid"])
    client.set_redirect_uris(list(redirect_uris))
    if new_secret:
        client.set_secret(new_secret)
    client.full_clean(exclude=["owner"])
    client.save()
    if post_logout_uris or client.get_post_logout_redirect_uris():
        client.set_post_logout_redirect_uris(list(post_logout_uris))
        client.save()

    profile, _ = ClientProfile.objects.get_or_create(client=client)
    profile.system, profile.visible_systems = system, visible
    profile.full_clean()
    profile.save()
    return client, new_secret


def rotate_secret(client_id):
    client = Client.objects.get(pk=client_id)
    secret = secrets.token_urlsafe(48)
    client.set_secret(secret)
    client.save(update_fields=["secret"])
    return secret
