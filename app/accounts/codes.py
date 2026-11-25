"""Confirm-with-a-code, once, for every place Argonauth emails a short code
to prove someone can read an address (connecting a login to an existing
account now; TLHH / CobraCards claims later).

The code lives in the person's session, hashed, with an expiry. Its tries are counted
in the limiter's table (argonauth/ratelimit.py), one atomic addition each: counted in
the session, a burst of simultaneous guesses all read the same number and all got a try.

A code is issued for one thing (`bound_to`: say, "this held login for this account")
and is good for that alone. Kept only "in this browser", a code mailed for one account
was accepted after the browser had moved on to another account's page (audit R-04).
"""
import hashlib
import hmac
import secrets
import time

from django.conf import settings

from argonauth import ratelimit

DIGITS = 6
LIFETIME = 5 * 60  # no longer than what it is used for: a held login lasts five minutes
MAX_TRIES = 5
TRIES = "code-tries"


def _digest(purpose, bound_to, code):
    return hmac.new(settings.SECRET_KEY.encode(), f"{purpose}\0{bound_to}\0{code}".encode(), hashlib.sha256).hexdigest()


def _state(request, purpose, bound_to):
    """The live code for exactly this, or None (anything else in its place is thrown away)."""
    key = f"code:{purpose}"
    state = request.session.get(key)
    if not state:
        return None
    lapsed = time.time() - state["at"] >= state.get("life", LIFETIME) or ratelimit.used(TRIES, state["digest"]) >= MAX_TRIES
    if lapsed or not hmac.compare_digest(str(state.get("for", "")), str(bound_to)):
        del request.session[key]
        return None
    return state


def issue(request, purpose, bound_to, lifetime=LIFETIME):
    """Start (or restart) a code for `purpose`, good for `bound_to` only and for
    `lifetime` seconds. Returns the code to send."""
    code = "".join(secrets.choice("0123456789") for _ in range(DIGITS))
    key = f"code:{purpose}"
    state = {"digest": _digest(purpose, bound_to, code), "for": str(bound_to), "at": time.time(), "life": lifetime}
    before = _state(request, purpose, bound_to)
    if before is not None:
        # Kept only to say "that code was replaced by a newer email" when the first email's
        # code is typed after Send Again (U2-10); never accepted. Forgotten when it would
        # have run out.
        state["replaced"] = {"digest": before["digest"], "until": before["at"] + before.get("life", LIFETIME)}
    request.session[key] = state
    return code


def pending(request, purpose, bound_to):
    return _state(request, purpose, bound_to) is not None


def check(request, purpose, code, bound_to):
    """True once, for the right code, for what it was issued for, in time, within the allowed tries."""
    key = f"code:{purpose}"
    state = _state(request, purpose, bound_to)
    if state is None:
        return False
    if not ratelimit.allow(TRIES, state["digest"], MAX_TRIES, state.get("life", LIFETIME)):
        request.session.pop(key, None)
        return False
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if hmac.compare_digest(state["digest"], _digest(purpose, bound_to, code)):
        del request.session[key]
        return True
    return False


def was_replaced(request, purpose, code, bound_to):
    """Is `code` the code this one replaced (an older email's), still within its time? Checks
    nothing and counts nothing: for choosing the words after `check` has said no."""
    state = request.session.get(f"code:{purpose}") or {}
    before = state.get("replaced")
    if not before or time.time() >= before["until"] or not hmac.compare_digest(str(state.get("for", "")), str(bound_to)):
        return False
    code = "".join(ch for ch in str(code) if ch.isdigit())
    return hmac.compare_digest(before["digest"], _digest(purpose, bound_to, code))


def discard(request, purpose):
    request.session.pop(f"code:{purpose}", None)


# --- The button that submits a code ----------------------------------------------------
# Ketura, 2026-11-24: for five seconds after a code is emailed, the button that submits
# it waits, counting down. Nobody has read the email and typed six digits in that time.
# Later than that the button is simply a button.
BUTTON_WAIT = 5
# allauth's own emailed codes keep their state in the session under these keys, with the
# same "at" (when the code was made, which is when it was sent). Only the first is in use.
ALLAUTH_CODE_KEYS = ("account_email_reauthentication_code",)


def button_wait(request):
    """Whole seconds the code button still has to wait in this browser; 0 for none."""
    newest = 0
    for key, state in request.session.items():
        if (key.startswith("code:") or key in ALLAUTH_CODE_KEYS) and isinstance(state, dict):
            newest = max(newest, state.get("at") or 0)
    left = BUTTON_WAIT - (time.time() - newest)
    return int(left + 0.999) if left > 0 else 0
