"""Signing an account out of everything, in one place.

Every caller says why (one of the reasons below), and each browser signed out is told that
reason on its next page, instead of the sentence a password change gives (audit U4-06). The
reason is kept in the cache under a digest of the session's key, which only that browser
holds, for as long as its session could have lasted.
"""
import hashlib

from django.conf import settings
from django.utils.translation import gettext as _

from . import recognised

# Why an account was signed out everywhere: the callers' words for it
EMAIL_REPLACED = "email-replaced"
LOGIN_REMOVED = "login-removed"
DELETED = "deleted"
SWITCHED_OFF = "switched-off"
SOME_CHANGE = "changed"


def _sentences():
    return {
        EMAIL_REPLACED: _("You were signed out here because an admin replaced the email address of your account, "
                          "and that signs it out everywhere. Sign in again to carry on."),
        LOGIN_REMOVED: _("You were signed out here because an admin removed a connected login from your account, "
                         "and that signs it out everywhere. Sign in again to carry on."),
        DELETED: _("You were signed out here because your account was deleted."),
        SWITCHED_OFF: _("You were signed out here because your account was switched off."),
        SOME_CHANGE: _("You were signed out here: a change to your account signed it out everywhere. "
                       "Sign in again to carry on."),
    }


# allauth's half-finished sign-ins, and this site's own, each kept in an anonymous session
# with the account it is for (audit N4-K3-01, W-10): the stashed login (waiting at the second
# step, at an emailed code, or at an unconfirmed address), the methods already used on the
# way in, "you already have an account" waiting to connect a provider login, and the page
# waiting for an address to be confirmed. Each is (session key, field in it or None).
PENDING_SIGN_INS = (
    ("account_login", "user_pk"),
    ("account_authentication_methods_user", None),
    ("pending_connect", "user"),
    ("argonauth_verifying", "user"),
)


def everywhere(user, why=SOME_CHANGE):
    """End every session of the account and every token an app holds for it, forget the
    browsers recognised for it, and end every sign-in to it that is part-way through. For
    the moments when someone else may be signed in: an admin's remedies, switching the
    account off, deleting it. `why` is one of the reasons above: each browser signed out is
    told it. Call it inside the same transaction as the change it goes with."""
    from allauth.idp.oidc.models import Token
    from allauth.usersessions.models import UserSession

    from .events import end_sessions

    from . import notices

    notices.note(user, notices.SIGNED_OUT)  # their own sessions for the account are theirs to end
    signed_in = set(UserSession.objects.filter(user=user).values_list("session_key", flat=True))
    signed_in |= set(_end_untracked_sessions(user))
    _remember_why(signed_in, why)
    end_sessions(user)
    Token.objects.filter(user=user).delete()
    recognised.forget(user)


def _cache_key(session_key):
    return "argonauth:signed-out:" + hashlib.sha256(session_key.encode()).hexdigest()


def _remember_why(session_keys, why):
    from django.core.cache import cache

    if why not in _sentences():
        why = SOME_CHANGE
    cache.set_many({_cache_key(key): why for key in session_keys if key}, settings.SESSION_COOKIE_AGE)


def why_signed_out(request):
    """The sentence for a browser signed out by `everywhere`, from the session cookie it still
    sends, or None if it was not (a password change, Sign Out Other Sessions). Told once."""
    from django.core.cache import cache

    session_key = request.COOKIES.get(settings.SESSION_COOKIE_NAME)
    if not session_key:
        return None
    key = _cache_key(session_key)
    why = cache.get(key)
    if why is None:
        return None
    cache.delete(key)
    return _sentences().get(why, _sentences()[SOME_CHANGE])


def _names(user):
    """The ways a session can name the account: Django's, and allauth's (the ID's hex)."""
    return {str(user.pk), getattr(user.pk, "hex", str(user.pk))}


def _concerns(data, names):
    """Is this session's data signed in as, or part-way into a sign-in to, the account?
    Returns "signed-in", "pending" or None."""
    from django.contrib.auth import SESSION_KEY

    if str(data.get(SESSION_KEY, "")) in names:
        return "signed-in"
    for key, field in PENDING_SIGN_INS:
        value = data.get(key)
        if isinstance(value, dict) and field is not None:
            value = value.get(field)
        if value is not None and str(value) in names:
            return "pending"
    return None


def half_finished(user, keep=None):
    """End every sign-in to the account that is part-way through (PENDING_SIGN_INS), and
    nothing else: for the person's own password change and reset (audit N5-L3-03). Their
    other signed-in sessions are ended by Django already (the session hash), but a sign-in
    waiting at its second step was begun with the old password and is not a session of the
    account yet. `keep` is the key of the session making the change, which is left alone."""
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    names = _names(user)
    doomed = [
        session.pk
        for session in Session.objects.filter(expire_date__gt=timezone.now()).exclude(pk=keep or "").iterator()
        if _concerns(session.get_decoded(), names) == "pending"
    ]
    Session.objects.filter(pk__in=doomed).delete()


def _end_untracked_sessions(user):
    """Sessions that the "where you're signed in" list does not know of: those signed in as
    the account without a row in it (one opened without a request, as a test's or a script's
    force_login does, or whose row is gone), and those part-way into a sign-in to it (above).
    The session table has no account column, so every live session is read: acceptable for
    the rare moments this is for. Returns the keys of the signed-in ones ended."""
    from django.contrib.sessions.models import Session
    from django.utils import timezone

    names = _names(user)
    doomed, signed_in = [], []
    for session in Session.objects.filter(expire_date__gt=timezone.now()).iterator():
        concerns = _concerns(session.get_decoded(), names)
        if concerns:
            doomed.append(session.pk)
            if concerns == "signed-in":
                signed_in.append(session.pk)
    Session.objects.filter(pk__in=doomed).delete()
    return signed_in
