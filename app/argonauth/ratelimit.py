"""A small rate limiter for Argonauth's own endpoints: "at most `limit` in any
`period` seconds, counted from the first". allauth's pages use allauth's own limiter,
configured in settings; this is for what allauth does not cover.

Counters are rows of accounts.RateCount. Each use is one UPDATE that adds one, so
simultaneous requests are all counted, and a counter lasts its whole period however
often it is used (audit R-11: on the cache, a daily limit forgot after five minutes
and a burst went straight through).
"""
import hashlib
import ipaddress
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone


def client_ip(request):
    """The visitor's address, by the same rule allauth uses (settings: "Who is asking")."""
    from allauth.account.adapter import get_adapter

    return get_adapter(request).get_client_ip(request)


def address_key(ip):
    """What a per-address limit counts by. An IPv6 customer is handed a whole /64, so
    that is counted as one; allauth's limiter and nginx do the same (audit R-10)."""
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return str(ip)
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def _name(scope, key):
    return hashlib.sha256(f"{scope}\0{key}".encode()).hexdigest()


def _counts():
    from accounts.models import RateCount

    return RateCount.objects


def used(scope, key):
    now = timezone.now()
    return _counts().filter(name=_name(scope, key), expires__gt=now).values_list("count", flat=True).first() or 0


def blocked(scope, key, limit, period):
    """Has (scope, key) used up its `limit`? Counts nothing itself: for limits where
    only some outcomes are counted (failed guesses), with `allow` for those."""
    return used(scope, key) >= limit


def hit(scope, key, period):
    """Count one use of (scope, key) and return how many that makes in the current
    `period` seconds (which began with the first)."""
    name = _name(scope, key)
    for _ in range(3):
        now = timezone.now()
        live = _counts().filter(name=name, expires__gt=now)
        if live.update(count=F("count") + 1):
            # Read after writing: every request sees at least its own addition
            return live.values_list("count", flat=True).first() or 1
        fresh = {"count": 1, "expires": now + timedelta(seconds=period)}
        if _counts().filter(name=name, expires__lte=now).update(**fresh):
            return 1
        try:
            with transaction.atomic():
                _counts().create(name=name, **fresh)
            return 1
        except IntegrityError:  # another request made the row first: count on it
            continue
    return None  # could not be counted: callers treat that as over any limit


def allow(scope, key, limit, period):
    """Count one use of (scope, key); False once more than `limit` fall in one `period` seconds."""
    count = hit(scope, key, period)
    return count is not None and count <= limit


def seconds_left(scope, key):
    """How long until the counter (or hold) for (scope, key) runs out; 0 if there is none."""
    expires = _counts().filter(name=_name(scope, key), expires__gt=timezone.now()).values_list("expires", flat=True).first()
    return max(0.0, (expires - timezone.now()).total_seconds()) if expires else 0.0


def hold(scope, key, seconds):
    """Mark (scope, key) as held for `seconds` from now, replacing any hold it had.
    `seconds_left` then says how much of it remains."""
    name, until = _name(scope, key), timezone.now() + timedelta(seconds=seconds)
    for _ in range(3):
        if _counts().filter(name=name).update(count=1, expires=until):
            return
        try:
            with transaction.atomic():
                _counts().create(name=name, count=1, expires=until)
            return
        except IntegrityError:
            continue


def clear(scope, key):
    _counts().filter(name=_name(scope, key)).delete()


def delete_expired():
    """For housekeeping: returns how many counters went."""
    return _counts().filter(expires__lte=timezone.now()).delete()[0]


def give_back(scope, key):
    """Undo one use of (scope, key) counted by `hit` or `allow` in the current period: for a
    use that was claimed before a slow check and then turned out not to be one of the uses
    the limit is for (a right secret). Never takes a counter below zero."""
    _counts().filter(name=_name(scope, key), expires__gt=timezone.now(), count__gt=0).update(count=F("count") - 1)
