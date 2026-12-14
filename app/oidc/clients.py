"""Creating and changing the apps that may sign people in. The only way in:
`manage.py client` (and `seed_dev` locally) call these; the admin cannot."""
import math
import secrets
import threading
import time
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
# a tenth of a second and 100 MiB, and client IDs are public. The rule (Ketura's Decision 6)
# is that an app's right secret is never refused for anything another address sent, while
# wrong secrets cannot buy an unbounded number of hashes. So:
#  - a secret found right is remembered (as a keyed digest, never the secret) in the shared
#    cache and let through without hashing or counting. The memory is renewed by use, so an
#    app in use never loses it, and lasts RIGHT_FOR after its last use (Q-02). The digest
#    covers the stored hash, so rotating a client's secret forgets the old one at once.
#  - any other check is claimed BEFORE the hash against this client from this address (S-16):
#    a burst from one address runs at most that many hashes. A check that turns out right is
#    given back, so an app's own right calls never use up its address's allowance.
#  - wrong secrets are also counted for this client from everywhere, after the hash; that
#    count is only ever held against an address that has itself sent this client a wrong
#    secret in the same period (Q-02). An address with no wrong secret for this client in
#    the period (the app's own server, a new server after a rotation, the first call after
#    the cache was emptied by a restore) is never refused because of other addresses, so a
#    flood from elsewhere cannot keep a right secret out.
# What bounds the hashing, per client and period: each address gets at most the per-address
# limit; all addresses together get at most the per-client limit plus one first check for
# each distinct address (cheap to have many of for IPv6, but each is also held by nginx). nginx's per-address pools sit in front, and the app runs four
# threads, so at most four hashes are ever in flight (app/argonauth/hashers.py).
# Counting per client and address also means one app on a server with a stale secret uses
# up only its own allowance there, never another app's (S-10).
#  - and whatever the counts allow, at most settings.CLIENT_SECRET_HASHING_SLOTS of the
#    process's threads hash app secrets at once (W-15, N4-K4-01). Many new addresses, one
#    first check each, could otherwise have every thread hashing at once, and ordinary pages
#    waited behind them for seconds. Only an address that has presented this client's right
#    secret before waits for a slot, up to CLIENT_SECRET_SLOT_WAIT seconds (Ketura's Decision
#    15); any other finds every slot busy and is answered at once. A check that gets no slot
#    is not made, is not counted, and is answered "try again in a second" (429 with
#    Retry-After), which a real app retries with the same code. A remembered right secret is
#    let through before any of this, so an app in use never needs a slot.
RIGHT_FOR = 30 * 24 * 60 * 60  # seconds after its last use that a right secret is remembered
_RENEW_AFTER = 10 * 60  # seconds: the memory is written again at most this often by use


@dataclass(frozen=True)
class SecretCheck:
    right: bool
    retry_after: int = 0  # more than 0: not checked at all; too many checks, try again then
    busy: bool = False  # not checked because every hashing slot was taken (with retry_after)


_slots_lock = threading.Lock()
_slots = None  # (how many, the semaphore), made on first use from the settings


def _hashing_slots():
    global _slots
    wanted = settings.CLIENT_SECRET_HASHING_SLOTS
    with _slots_lock:
        if _slots is None or _slots[0] != wanted:
            _slots = (wanted, threading.BoundedSemaphore(wanted))
        return _slots[1]


def _hash_in_a_slot(client, secret, wait):
    """client.check_secret(secret) in one of the hashing slots, or None if none came free
    within `wait` seconds (nothing was hashed)."""
    slots = _hashing_slots()
    if not (slots.acquire(timeout=wait) if wait > 0 else slots.acquire(blocking=False)):
        return None
    try:
        return client.check_secret(secret)
    finally:
        slots.release()


def _remembered(client, secret):
    mark = salted_hmac("argonauth.client-secret", f"{client.pk}\0{client.secret}\0{secret}").hexdigest()
    return f"argonauth:client-secret:{mark}"


def is_remembered(client, secret):
    """Was `secret` found to be `client`'s secret, and used, within the last RIGHT_FOR seconds?
    (No hash.) Counts as a use: the memory is renewed."""
    if not secret:
        return False
    key = _remembered(client, secret)
    written = cache.get(key)
    if not written:
        return False
    now = int(time.time())
    if written is True or not isinstance(written, int) or now - written >= _RENEW_AFTER:
        cache.set(key, now, RIGHT_FOR)
    return True


def _known_address(client, address):
    """The mark of an address that has presented `client`'s right secret before (Decision 15)."""
    mark = salted_hmac("argonauth.client-known-address", f"{client.pk}\0{address}").hexdigest()
    return f"argonauth:client-known-address:{mark}"


def _retry_after(scope, key):
    from argonauth.ratelimit import seconds_left

    return max(1, math.ceil(seconds_left(scope, key)))


def check_secret(client, secret, address):
    """Is `secret` the secret of `client`, asked from `address` (ratelimit.address_key)?"""
    from argonauth.ratelimit import allow, give_back, hit, used

    if is_remembered(client, secret):
        return SecretCheck(True)
    limits = settings.CLIENT_SECRET_CHECKS
    (per_address, period), (per_client, client_period) = limits["per_address"], limits["per_client"]
    this_address = ("client-secret-address", f"{client.pk}\0{address}")
    wrong_here = ("client-secret-wrong", f"{client.pk}\0{address}")
    everywhere = ("client-secret-client", client.pk)
    if not allow(*this_address, per_address, period):
        return SecretCheck(False, retry_after=_retry_after(*this_address))
    # Only an address that has itself been wrong for this client lately is held to what
    # all the others did (and its check is claimed there before the hash, like its own)
    suspect = used(*wrong_here) > 0
    if suspect and not allow(*everywhere, per_client, client_period):
        return SecretCheck(False, retry_after=_retry_after(*everywhere))
    known = cache.get(_known_address(client, address)) is not None
    right = _hash_in_a_slot(client, secret, settings.CLIENT_SECRET_SLOT_WAIT if known else 0)
    if right is None:
        # Not checked: none of it counts, and the app is told to come back in a second
        give_back(*this_address)
        if suspect:
            give_back(*everywhere)
        return SecretCheck(False, retry_after=1, busy=True)
    if right:
        give_back(*this_address)
        if suspect:
            give_back(*everywhere)
        cache.set(_remembered(client, secret), int(time.time()), RIGHT_FOR)
        cache.set(_known_address(client, address), 1, RIGHT_FOR)
        return SecretCheck(True)
    hit(*wrong_here, period)
    if not suspect:
        hit(*everywhere, client_period)
    return SecretCheck(False)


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


def site_for_client_id(client_id):
    """Which of the Council's sites (settings.NOTIFY_SITES) a client is, judged from its ID
    alone: one named after the site, or after it and a hyphen (`gemp`, `gemp-dev`), is that
    site's; any other is none. Used for a new client saved without `site`, and (as it was
    then) by the migration that gave existing clients theirs (links 0005)."""
    lowered = client_id.lower()
    for site in settings.NOTIFY_SITES:
        if lowered == site or lowered.startswith(site + "-"):
            return site
    return ""


@transaction.atomic
def save_client(*, client_id, name, redirect_uris, system=None, visible=None, post_logout_uris=None, secret=None,
                site=None):
    """Create a client, or change an existing one's settings.

    `system`, `visible`, `post_logout_uris` and `site` left as None are kept as they are on
    an existing client (and are empty on a new one, but for `site`, which a new client takes
    from its ID: site_for_client_id): saving a client again to change one thing does not
    wipe the others (audit R-12). Its secret is kept unless given. `site` is which of the
    Council's sites a sign-in to this client counts for (accounts.KnownToSite); "" for none.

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
    if site is None:
        site = existing.site if existing else site_for_client_id(client_id)
    if site and site not in settings.NOTIFY_SITES:
        raise ValidationError(f"Unknown site: {site} (one of {', '.join(settings.NOTIFY_SITES)})")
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
    profile.system, profile.visible_systems, profile.site = system, visible, site
    profile.full_clean()
    profile.save()
    return client, new_secret


def rotate_secret(client_id):
    """A new secret for the client whose ID is exactly `client_id` (as `lookup`)."""
    client = lookup(client_id)
    if client is None:
        raise Client.DoesNotExist(client_id)
    secret = secrets.token_urlsafe(48)
    client.set_secret(secret)
    client.save(update_fields=["secret"])
    return secret
