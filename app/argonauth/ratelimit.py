"""A small fixed-window rate limiter on Django's cache (a database table in
production), for Argonauth's own endpoints. allauth's pages use allauth's own
limiter, configured in settings; this is for what allauth does not cover."""
import time

from django.core.cache import cache


def client_ip(request):
    # Host nginx sets X-Real-IP from the connection; nothing else can reach the app
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR", "")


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
