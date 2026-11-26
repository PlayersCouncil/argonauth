"""Browsers that have signed in to an account before (Ketura's Decision 8 on the third audit pass).

Guessing at a username from many addresses can reach the ceiling on wrong passwords for
that name from everywhere (accounts/throttle.py), and from then on the name waits a minute
between tries for everyone, its owner included. A browser that has completed a sign-in to
the account is spared that: its password checks for its own account meet a wait of their
own instead, on the same schedule, counted against the browser. A browser signed in to the
account now is treated the same, by its session, so "Confirm It's You" and Change Password
are never refused because of what strangers did to the username.

- The browser keeps a random token in a long-lived cookie (settings.RECOGNISED_COOKIE_NAME),
  set when a sign-in completes, by any method, after the second step where there is one
  (Django's user_logged_in, which allauth sends only then; the cookie itself is written by
  RecognisedBrowserMiddleware, since the signal has no response). It outlives sign-out:
  that is the point. A year from the last sign-in completed in that browser: the cookie and
  the row are both renewed then, and only then.
- Only a digest of the token is kept, with the account and when it was made and last used;
  at most settings.RECOGNISED_PER_ACCOUNT per account, the oldest dropped.
- It is looked up by that digest alone, in one indexed read, and compared with the account's
  own names, read whatever was typed: nothing about it differs by whether what was typed
  belongs to anyone. A browser with no cookie does no look-up at all.
- It is recognised at one name only: the one its last sign-in was typed with (for a sign-in
  with Discord or Google, the username), while that name is still the account's. The
  account's other names meet a stranger's waits from it. Matched at every name of the
  account, the cookie told whoever sat down next at a shared computer which addresses were
  that account's (fourth pass W-08): what it shows now is only whether a name is the one
  last typed in that browser, which the browser itself offers to fill in.
- It grants nothing else: never a sign-in, never "Confirm It's You", never the browser that
  registered (accounts/views.py).
- The Sessions page lists an account's recognised browsers, each with Forget, and Forget All;
  signing out offers to forget the browser in use (Ketura's Decision 13; accounts/views.py).
- `forget(user)` drops every token of an account, wherever its standing changes: password
  changed, set or reset, an admin's password form, an admin's remedies and erasure
  (accounts/signout.py), switched off, end_all_sessions, Django's own `changepassword`
  command (accounts/models.py, User.save). Housekeeping drops tokens with no sign-in for
  settings.RECOGNISED_KEPT_UNUSED.
"""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.utils import timezone


def _rows():
    from .models import RecognisedBrowser

    return RecognisedBrowser.objects


def _digest(token):
    return hashlib.sha256(f"argonauth.recognised\0{token}".encode()).hexdigest()


def _names(user_id, username):
    """Every name sign-in accepts for the account: its username and its verified addresses,
    tidied as accounts/throttle.py tidies what is typed."""
    from allauth.account.models import EmailAddress

    emails = EmailAddress.objects.filter(user_id=user_id, verified=True).values_list("email", flat=True)
    return {str(username).strip().lower()} | {str(email).strip().lower() for email in emails}


def _name_digest(name):
    return hashlib.sha256(f"argonauth.recognised.name\0{name}".encode()).hexdigest()


def key_for(request, name):
    """What this browser's own wait is counted by, if it is recognised for the account
    `name` (as tidied by throttle.identifier) belongs to; None if it is not.

    A browser signed in to the account now is recognised at all of the account's names: it
    can see them all on its own pages. A signed-out browser is recognised by its cookie at
    the one name its last sign-in was typed with, and only while that is still a name of
    the account (W-08)."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and getattr(request, "session", None) is not None:
        if request.session.session_key and name in _names(user.pk, user.get_username()):
            return f"session\0{request.session.session_key}"
    token = getattr(request, "COOKIES", {}).get(settings.RECOGNISED_COOKIE_NAME)
    if not token:
        return None
    digest = _digest(token)
    row = _rows().filter(digest=digest).values_list("user_id", "user__username", "name_digest").first()
    if row is None:
        return None
    # The account's names are read whatever was typed, so that the work done is the same
    # for the token's own name, another of the account's and a name of nobody
    names = _names(row[0], row[1])
    if row[2] and _name_digest(name) == row[2] and name in names:
        return f"browser\0{digest}"
    return None


NAME_TYPED = "argonauth_recognised_name"


def note_name(request, user, name):
    """A right password for `user`, typed as `name` (throttle.identifier's tidying), by a
    browser not signed in: kept in the session for `remember`, should this become a completed
    sign-in (now, or after the second step)."""
    session = getattr(request, "session", None)
    if session is not None and not getattr(getattr(request, "user", None), "is_authenticated", False):
        session[NAME_TYPED] = [str(user.pk), name]


@receiver(user_logged_in)
def _signed_in(sender, request, user, **kwargs):
    # Sent by Django's login(), which allauth calls only once a sign-in is complete: after
    # the second step, and after the email address is confirmed where that is required
    if request is not None:
        request.argonauth_recognise = user


def remember(request, response, user):
    """After a completed sign-in: this browser is recognised for `user` from now on, at the
    name this sign-in was typed with (the username, for a sign-in with Discord or Google)."""
    now = timezone.now()
    noted = request.session.pop(NAME_TYPED, None) if getattr(request, "session", None) is not None else None
    name = noted[1] if noted and noted[0] == str(user.pk) else str(user.get_username()).strip().lower()
    token = request.COOKIES.get(settings.RECOGNISED_COOKIE_NAME)
    if not token or not _rows().filter(digest=_digest(token), user=user).update(last_used=now, name_digest=_name_digest(name)):
        if token:
            # One token a browser: it was another account's (or is long forgotten)
            _rows().filter(digest=_digest(token)).delete()
        token = secrets.token_urlsafe(32)
        _rows().create(
            user=user, digest=_digest(token), made=now, last_used=now, name_digest=_name_digest(name),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:200],
        )
        keep = _rows().filter(user=user).order_by("-last_used", "-pk").values_list("pk", flat=True)[: settings.RECOGNISED_PER_ACCOUNT]
        _rows().filter(user=user).exclude(pk__in=list(keep)).delete()
    response.set_cookie(
        settings.RECOGNISED_COOKIE_NAME,
        token,
        max_age=settings.RECOGNISED_COOKIE_AGE,
        path="/",
        secure=settings.SESSION_COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )


def this_browser(request):
    """The recognised browser this request's cookie names, or None."""
    token = getattr(request, "COOKIES", {}).get(settings.RECOGNISED_COOKIE_NAME)
    return _rows().filter(digest=_digest(token)).select_related("user").first() if token else None


def of_account(request, user):
    """`user`'s recognised browsers for the Sessions page, most recently signed in first, each
    with `is_current` set for the one this request comes from."""
    token = request.COOKIES.get(settings.RECOGNISED_COOKIE_NAME)
    mine = _digest(token) if token else None
    rows = list(_rows().filter(user=user).order_by("-last_used", "-pk"))
    for row in rows:
        row.is_current = row.digest == mine
    return rows


def clear_cookie(response):
    response.delete_cookie(settings.RECOGNISED_COOKIE_NAME, path="/", samesite="Lax")


def forget_chosen(request, response, user, pk=None):
    """Forget one of `user`'s recognised browsers (by its id), or all of them (pk None), at
    the person's own asking: only ever the account's own. Clears the cookie when the browser
    in use is among them, and writes it to the account log. Returns how many went."""
    from .events import record

    rows = _rows().filter(user=user) if pk is None else _rows().filter(user=user, pk=pk)
    chosen = list(rows)
    if not chosen:
        return 0
    token = request.COOKIES.get(settings.RECOGNISED_COOKIE_NAME)
    _rows().filter(pk__in=[row.pk for row in chosen]).delete()
    if token and any(row.digest == _digest(token) for row in chosen):
        clear_cookie(response)
    if pk is None:
        record(user, "recognised_browsers_forgotten", str(len(chosen)), request)
    else:
        row = chosen[0]
        record(user, "recognised_browser_forgotten", describe_row(row), request)
    return len(chosen)


def forget_this_browser(request, response):
    """Forget the token in this browser's own cookie, and the cookie: for someone who has
    just signed out, so nothing but the cookie decides which. Written to that account's log."""
    from .events import record

    row = this_browser(request)
    if row is not None:
        row.delete()
        record(row.user, "recognised_browser_forgotten", describe_row(row), request)
    clear_cookie(response)


def describe_row(row):
    """"Firefox on Windows" for the account log, in the site's own language whoever reads it."""
    from django.utils import translation

    from .useragent import describe

    with translation.override(settings.LANGUAGE_CODE):
        return describe(row.user_agent) if row.user_agent else ""


def forget(user):
    """Forget every recognised browser of this account. Returns how many there were."""
    return _rows().filter(user=user).delete()[0]


def forget_all():
    """Every browser of every account (end_all_sessions). Returns how many there were."""
    return _rows().all().delete()[0]


def prune():
    """For housekeeping: tokens with no sign-in for settings.RECOGNISED_KEPT_UNUSED. Returns how many went."""
    return _rows().filter(last_used__lt=timezone.now() - timedelta(seconds=settings.RECOGNISED_KEPT_UNUSED)).delete()[0]
