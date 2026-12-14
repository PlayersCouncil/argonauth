"""Wrong passwords: a wait that grows, in place of a lockout.

Everywhere a password is checked (sign-in, "Confirm It's You", the old-password box on
Change Password, the "you already have an account" page, the password on a confirmation
link opened elsewhere) goes through the adapter's `authenticate`, and that takes an
attempt here first (`begin`), before any hashing.

- The first few wrong passwords cost nothing. After that each one must wait before the
  next try: 1 second, then 2, 4, 8 ... up to a minute. The right password after the wait
  gets in and clears it; so does finishing a password reset.
- The wait belongs to what was typed (the username or the email address, tidied) together
  with where it was typed from (the network address; a whole /64 for IPv6). It does not
  belong to the account: someone guessing at a name from one place does not slow the owner
  signing in from another, and nothing about the wait shows whether the name exists or
  which email address goes with which username. (A lockout on the account did both: it
  could be held shut by anyone, and locking a username and then trying addresses showed
  which one was that account's.)
- Behind that, a much looser count of wrong passwords for one name from everywhere, so
  that guessing from many addresses is also bounded.
- A browser that has signed in to the account before, or is signed in to it now, has a
  wait of its own in place of those two, on the same schedule (accounts/recognised.py,
  Ketura's Decision 8 on the third audit pass): what strangers do to the name does not
  shut its owner out of a browser the owner has used.
- Per network address, whoever for: a count of wrong passwords (shared by everyone behind
  one router, so short and loose, and it says so when it refuses), and a count of every
  password check, right or wrong, so that one address cannot keep the four worker threads
  hashing (third pass Q-09). Each says what it is when it refuses: wrong passwords from
  the network, or simply many sign-ins from it (a venue, a household), which is no sign of
  anything wrong (fourth pass W-07).
- A recognised browser at its own account's name, and a signed-in session asked for its
  password ("Confirm It's You", Change Password), are not refused by either per-address
  count (Ketura's Decision 10, its addition): one person on a venue's Wi-Fi sending ten
  requests a minute would otherwise stop everyone there, and the owner's own browser with
  them. Their checks still count toward them, so that strangers behind the same address are
  bounded by the whole address's traffic, and their own wait bounds their wrong passwords.
- Signed-in sessions have a ceiling of their own instead, thirty password checks a minute
  per network address, right or wrong (Ketura's Decision 16): without it one address with
  many accounts of its own could keep the threads hashing at those two pages (fifth pass
  N5-L1-01, Q-09 by another door).
- Each count is claimed before the hash, in one statement (argonauth/ratelimit.py, `claim`):
  of requests sent together, each sees the attempts the others took, so a burst is checked
  no faster than one request at a time would be (third pass Q-01). A right password gives
  its claims back.
- While a wait runs the answer is an immediate "try again in N seconds". The attempt is
  neither hashed nor counted, and no request is ever held open: there are four worker
  threads, and a sleeping request would take one.

Nothing here ends a session that already exists.
"""
import math

from django.conf import settings

from argonauth import ratelimit

from . import recognised

FAILS = "password-wrong"  # a name from one address
FAILS_ANYWHERE = "password-wrong-anywhere"  # a name from everywhere
OWN = "password-wrong-own"  # a recognised browser, or a signed-in session, at its own account
FROM_ADDRESS = "login-failed"  # wrong passwords from one network address, whoever for
CHECKS = "password-checks"  # every password check from one network address
SIGNED_IN = "password-checks-signed-in"  # every password check by a signed-in session, from one network address
NAME_SCOPES = (FAILS, FAILS_ANYWHERE, OWN)


class Waiting(Exception):
    """Refused before any hashing: try again in `seconds`. `network` is the network address's
    count that refused (FROM_ADDRESS or CHECKS), or None when it is the name's."""

    def __init__(self, seconds, network=None):
        super().__init__(seconds)
        self.seconds, self.network = seconds, network


def identifier(credentials):
    """What a sign-in attempt is counted by: the name as typed, tidied exactly as far as
    sign-in itself tidies it (case, and spaces around it), so that the spellings that can
    mean one account are one name and no other spelling is. A look-alike that sign-in
    would never accept is a name of its own, whether or not the real one is registered.
    A check that names both (the password again, for someone signed in) goes by username."""
    typed = credentials.get("username") or credentials.get("email") or ""
    return str(typed).strip().lower()


def _place(request):
    return ratelimit.address_key(ratelimit.client_ip(request))


def _here(request, name):
    return f"{name}\0{_place(request)}"


def wait_for(wrong_so_far):
    """Seconds to wait after the `wrong_so_far`-th wrong password in a row."""
    over = wrong_so_far - settings.PASSWORD_FREE_TRIES
    return 0 if over < 0 else min(settings.PASSWORD_WAIT_MAX, 2 ** over)


def _growing(count, _left):
    return wait_for(count)


def _anywhere(count, _left):
    return settings.PASSWORD_WAIT_MAX if count > settings.PASSWORD_WRONG_ANYWHERE[0] else 0


def _to_the_end(limit):
    # The use that reaches the limit holds the rest of the period
    return lambda count, left: left if count >= limit else 0


def _plan(request, credentials):
    """The counts one password check takes, in order: (scope, key, period, wait, on a
    right password: "clear" | "undo" | "keep", whether it refuses). One that does not refuse
    is counted when it can be and passed over when it is spent."""
    name = identifier(credentials)
    own = recognised.key_for(request, name)
    if own:
        names = [(OWN, own, settings.PASSWORD_WRONG_MEMORY, _growing, "clear", True)]
    else:
        limit, period = settings.PASSWORD_WRONG_ANYWHERE
        names = [
            (FAILS, _here(request, name), settings.PASSWORD_WRONG_MEMORY, _growing, "clear", True),
            (FAILS_ANYWHERE, name, period, _anywhere, "undo", True),
        ]
    place = _place(request)
    user = getattr(request, "user", None)
    signed_in = bool(user is not None and user.is_authenticated)
    # Decision 10's addition: the network's counts do not refuse the account's own browser,
    # nor a signed-in session; Decision 16: the signed-in have a ceiling of their own
    refuses = not (own or signed_in)
    wrong_limit, wrong_period = settings.LOGIN_FAILURES_PER_ADDRESS
    checks_limit, checks_period = settings.PASSWORD_CHECKS_PER_ADDRESS
    plan = names + [
        (FROM_ADDRESS, place, wrong_period, _to_the_end(wrong_limit), "undo", refuses),
        (CHECKS, place, checks_period, _to_the_end(checks_limit), "keep", refuses),
    ]
    if signed_in:
        ceiling, period = settings.SIGNED_IN_PASSWORD_CHECKS_PER_ADDRESS
        plan.append((SIGNED_IN, place, period, _to_the_end(ceiling), "keep", True))
    return plan


class Attempt:
    """One password check, its counts taken. Call `right()` or `wrong()` after the hash."""

    def __init__(self, taken):
        self.taken = taken  # [(scope, key, on_right, Claim)]

    def right(self):
        for scope, key, on_right, claimed in self.taken:
            if on_right == "clear":
                ratelimit.clear(scope, key)
            elif on_right == "undo":
                ratelimit.undo(claimed)

    def wrong(self):
        """Every count stands. Returns the whole seconds before the next try of this name
        from here, if this one started a wait (0 if not), so that the page can say so now."""
        return math.ceil(max([ratelimit.held_for(scope, key) for scope, key, _, _ in self.taken if scope in NAME_SCOPES] or [0]))


def begin(request, credentials):
    """Take an attempt at a password check, before any hashing: an Attempt, or Waiting
    raised with nothing counted."""
    taken = []
    for scope, key, period, wait, on_right, refuses in _plan(request, credentials):
        claimed = ratelimit.claim(scope, key, period, wait)
        if isinstance(claimed, ratelimit.Refused):
            if not refuses:
                continue  # spent by others: this check goes ahead uncounted by it
            for _, _, _, earlier in taken:
                ratelimit.undo(earlier)
            if scope in NAME_SCOPES:
                # The longest of the name's holds, so that the N said is the one that matters
                seconds = max([claimed.refused] + [ratelimit.held_for(s, k) for s, k, _, _ in taken])
                raise Waiting(math.ceil(seconds))
            raise Waiting(math.ceil(claimed.refused), network=scope)
        taken.append((scope, key, on_right, claimed))
    return Attempt(taken)


# --- For looking, not deciding ----------------------------------------------------------
# What a browser that is not recognised would be told now, without taking anything.

def seconds_to_wait(request, credentials):
    """Whole seconds before this name may be tried again from here; 0 for now."""
    name = identifier(credentials)
    return math.ceil(max(ratelimit.held_for(FAILS, _here(request, name)), ratelimit.held_for(FAILS_ANYWHERE, name)))


def network_seconds_to_wait(request):
    """Whole seconds before anyone at this network address may try a password again; 0 for now."""
    place = _place(request)
    return math.ceil(max(ratelimit.held_for(FROM_ADDRESS, place), ratelimit.held_for(CHECKS, place)))


def wrong(request, credentials):
    """A wrong password, counted as a check would count it (refused and uncounted while a
    wait runs). Returns the seconds the next try must wait."""
    try:
        return begin(request, credentials).wrong()
    except Waiting as waiting:
        return waiting.seconds


def forget(request, user):
    """After a completed password reset: every name of this account starts again, from
    here and in the count kept for everywhere."""
    from allauth.account.models import EmailAddress

    names = [identifier({"username": user.get_username()})]
    names += [identifier({"email": email}) for email in EmailAddress.objects.filter(user=user).values_list("email", flat=True)]
    for name in names:
        if request is not None:
            ratelimit.clear(FAILS, _here(request, name))
        ratelimit.clear(FAILS_ANYWHERE, name)
