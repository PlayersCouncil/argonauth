"""Wrong passwords: a wait that grows, in place of a lockout.

Everywhere a password is checked (sign-in, "Confirm It's You", the old-password box on
Change Password, the "you already have an account" page) goes through the adapter's
`authenticate`, and that asks here first.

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
- While a wait runs the answer is an immediate "try again in N seconds". The attempt is
  neither hashed nor counted, and no request is ever held open: there are four worker
  threads, and a sleeping request would take one.

Nothing here ends a session that already exists.
"""
import math

from django.conf import settings

from argonauth import ratelimit

FAILS, WAIT = "password-wrong", "password-wait"
FAILS_ANYWHERE, WAIT_ANYWHERE = "password-wrong-anywhere", "password-wait-anywhere"
FROM_ADDRESS = "login-failed"  # wrong passwords from one network address, whoever for


def identifier(credentials):
    """What a sign-in attempt is counted by: the name as typed, tidied exactly as far as
    sign-in itself tidies it (case, and spaces around it), so that the spellings that can
    mean one account are one name and no other spelling is. A look-alike that sign-in
    would never accept is a name of its own, whether or not the real one is registered.
    A check that names both (the password again, for someone signed in) goes by username."""
    typed = credentials.get("username") or credentials.get("email") or ""
    return str(typed).strip().lower()


def _here(request, name):
    return f"{name}\0{ratelimit.address_key(ratelimit.client_ip(request))}"


def wait_for(wrong_so_far):
    """Seconds to wait after the `wrong_so_far`-th wrong password in a row."""
    over = wrong_so_far - settings.PASSWORD_FREE_TRIES
    return 0 if over < 0 else min(settings.PASSWORD_WAIT_MAX, 2 ** over)


def seconds_to_wait(request, credentials):
    """Whole seconds before this name may be tried again from here; 0 for now."""
    name = identifier(credentials)
    left = max(ratelimit.seconds_left(WAIT, _here(request, name)), ratelimit.seconds_left(WAIT_ANYWHERE, name))
    return math.ceil(left)


def network_seconds_to_wait(request):
    """Whole seconds before anyone at this network address may try a password again: it
    has sent too many wrong ones, for whatever names. 0 for now."""
    key = ratelimit.address_key(ratelimit.client_ip(request))
    limit, _period = settings.LOGIN_FAILURES_PER_ADDRESS
    return math.ceil(ratelimit.seconds_left(FROM_ADDRESS, key)) if ratelimit.blocked(FROM_ADDRESS, key, limit, _period) else 0


def wrong(request, credentials):
    """A wrong password was given. Counted the same whether or not the name is anyone's."""
    name = identifier(credentials)
    count = ratelimit.hit(FAILS, _here(request, name), settings.PASSWORD_WRONG_MEMORY)
    wait = wait_for(count if count is not None else 10**6)
    if wait:
        ratelimit.hold(WAIT, _here(request, name), wait)
    limit, period = settings.PASSWORD_WRONG_ANYWHERE
    if not ratelimit.allow(FAILS_ANYWHERE, name, limit, period):
        ratelimit.hold(WAIT_ANYWHERE, name, settings.PASSWORD_WAIT_MAX)
    ratelimit.allow(FROM_ADDRESS, ratelimit.address_key(ratelimit.client_ip(request)), *settings.LOGIN_FAILURES_PER_ADDRESS)


def right(request, credentials):
    """The right password: the count for this name from here starts again."""
    name = identifier(credentials)
    ratelimit.clear(FAILS, _here(request, name))
    ratelimit.clear(WAIT, _here(request, name))


def forget(request, user):
    """After a completed password reset: every name of this account starts again, from
    here and in the count kept for everywhere."""
    from allauth.account.models import EmailAddress

    names = [identifier({"username": user.get_username()})]
    names += [identifier({"email": email}) for email in EmailAddress.objects.filter(user=user).values_list("email", flat=True)]
    for name in names:
        if request is not None:
            ratelimit.clear(FAILS, _here(request, name))
            ratelimit.clear(WAIT, _here(request, name))
        ratelimit.clear(FAILS_ANYWHERE, name)
        ratelimit.clear(WAIT_ANYWHERE, name)
