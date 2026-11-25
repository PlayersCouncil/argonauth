"""Signing an account out of everything, in one place."""
from . import recognised


def everywhere(user):
    """End every session of the account and every token an app holds for it, and forget
    the browsers recognised for it. For the moments when someone else may be signed in:
    an admin's remedies, switching the account off, erasure. Call it inside the same
    transaction as the change it goes with."""
    from allauth.idp.oidc.models import Token

    from .events import end_sessions

    from . import notices

    notices.note(user, notices.SIGNED_OUT)  # their own sessions for the account are theirs to end
    end_sessions(user)
    _end_untracked_sessions(user)
    Token.objects.filter(user=user).delete()
    recognised.forget(user)


def _end_untracked_sessions(user):
    """Sessions of the account that the "where you're signed in" list does not know of
    (one opened without a request, as a test's or a script's force_login does, or whose
    list row is gone). The session table has no account column, so every live session
    is read: acceptable for the rare moments this is for."""
    from django.contrib.auth import SESSION_KEY
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    mine = str(user.pk)
    doomed = [
        session.pk
        for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator()
        if str(session.get_decoded().get(SESSION_KEY, "")) == mine
    ]
    Session.objects.filter(pk__in=doomed).delete()
