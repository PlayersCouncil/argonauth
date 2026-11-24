"""A small fixed-window rate limiter on Django's cache (a database table in
production), for Argonauth's own endpoints. allauth's pages use allauth's own
limiter, configured in settings; this is for what allauth does not cover."""
import time

from django.core.cache import cache


def client_ip(request):
    """The visitor's address, by the same rule allauth uses (settings: "Who is asking")."""
    from allauth.account.adapter import get_adapter

    return get_adapter(request).get_client_ip(request)


def blocked(scope, key, limit, period):
    """Has (scope, key) used up its `limit` for the current period? Counts nothing itself:
    for limits where only some outcomes are counted (failed guesses), with `allow` for those."""
    window = int(time.time() // period)
    return (cache.get(f"rl:{scope}:{key}:{window}") or 0) >= limit


def allow(scope, key, limit, period):
    """Count one use of (scope, key); False once `limit` uses fall in the current `period` seconds."""
    window = int(time.time() // period)
    cache_key = f"rl:{scope}:{key}:{window}"
    if cache.add(cache_key, 1, timeout=period):
        return True
    try:
        return cache.incr(cache_key) <= limit
    except ValueError:  # expired between add and incr
        cache.add(cache_key, 1, timeout=period)
        return True
