"""Confirm-with-a-code, once, for every place Argonauth emails a short code
to prove someone can read an address (connecting a login to an existing
account now; TLHH / CobraCards claims later).

The code lives in the person's session, hashed, with an expiry and a limited
number of tries. Nothing is stored server-side beyond the session.
"""
import hashlib
import hmac
import secrets
import time

from django.conf import settings

DIGITS = 6
LIFETIME = 15 * 60
MAX_TRIES = 5


def _digest(purpose, code):
    return hmac.new(settings.SECRET_KEY.encode(), f"{purpose}:{code}".encode(), hashlib.sha256).hexdigest()


def issue(request, purpose):
    """Start (or restart) a code for `purpose`. Returns the code to send."""
    code = "".join(secrets.choice("0123456789") for _ in range(DIGITS))
    request.session[f"code:{purpose}"] = {"digest": _digest(purpose, code), "at": time.time(), "tries": 0}
    return code


def pending(request, purpose):
    state = request.session.get(f"code:{purpose}")
    return bool(state and time.time() - state["at"] < LIFETIME and state["tries"] < MAX_TRIES)


def check(request, purpose, code):
    """True once, for the right code, in time, within the allowed tries."""
    key = f"code:{purpose}"
    state = request.session.get(key)
    if not state or time.time() - state["at"] >= LIFETIME or state["tries"] >= MAX_TRIES:
        request.session.pop(key, None)
        return False
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if hmac.compare_digest(state["digest"], _digest(purpose, code)):
        del request.session[key]
        return True
    state["tries"] += 1
    request.session[key] = state
    return False


def discard(request, purpose):
    request.session.pop(f"code:{purpose}", None)
