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
  that is the point. A year, renewed at each sign-in.
- Only a digest of the token is kept, with the account and when it was made and last used;
  at most settings.RECOGNISED_PER_ACCOUNT per account, the oldest dropped.
- It is looked up by that digest alone, in one indexed read, and compared with the account's
  own names, read whatever was typed: nothing about it differs by whether what was typed
  belongs to anyone. A browser with no cookie does no look-up at all.
- It grants nothing else: never a sign-in, never "Confirm It's You", never the browser that
  registered (accounts/views.py).
- `forget(user)` drops every token of an account, wherever its standing changes: password
  changed, set or reset, an admin's password form, an admin's remedies and erasure
  (accounts/signout.py), switched off, end_all_sessions. Housekeeping drops tokens unused
  for settings.RECOGNISED_KEPT_UNUSED.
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


def key_for(request, name):
    """What this browser's own wait is counted by, if it is recognised for the account
    `name` (as tidied by throttle.identifier) belongs to; None if it is not."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and getattr(request, "session", None) is not None:
        if request.session.session_key and name in _names(user.pk, user.get_username()):
            return f"session\0{request.session.session_key}"
    token = getattr(request, "COOKIES", {}).get(settings.RECOGNISED_COOKIE_NAME)
    if not token:
        return None
    digest = _digest(token)
    row = _rows().filter(digest=digest).values_list("user_id", "user__username").first()
    if row is None:
        return None
    # Read whatever was typed, so that a name of the account and a name of nobody cost the same
    if name in _names(*row):
        return f"browser\0{digest}"
    return None


@receiver(user_logged_in)
def _signed_in(sender, request, user, **kwargs):
    # Sent by Django's login(), which allauth calls only once a sign-in is complete: after
    # the second step, and after the email address is confirmed where that is required
    if request is not None:
        request.argonauth_recognise = user


def remember(request, response, user):
    """After a completed sign-in: this browser is recognised for `user` from now on."""
    now = timezone.now()
    token = request.COOKIES.get(settings.RECOGNISED_COOKIE_NAME)
    if not token or not _rows().filter(digest=_digest(token), user=user).update(last_used=now):
        if token:
            # One token a browser: it was another account's (or is long forgotten)
            _rows().filter(digest=_digest(token)).delete()
        token = secrets.token_urlsafe(32)
        _rows().create(user=user, digest=_digest(token), made=now, last_used=now)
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


def forget(user):
    """Forget every recognised browser of this account. Returns how many there were."""
    return _rows().filter(user=user).delete()[0]


def forget_all():
    """Every browser of every account (end_all_sessions). Returns how many there were."""
    return _rows().all().delete()[0]


def prune():
    """For housekeeping: tokens unused for settings.RECOGNISED_KEPT_UNUSED. Returns how many went."""
    return _rows().filter(last_used__lt=timezone.now() - timedelta(seconds=settings.RECOGNISED_KEPT_UNUSED)).delete()[0]
