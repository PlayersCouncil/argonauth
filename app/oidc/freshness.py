"""When this browser session last proved who is signed in: the `auth_time` of an ID token,
and what `max_age` and `prompt=login` are measured against.

Only this session's own sign-ins count. allauth notes each password, code, two-factor,
social and re-authentication step in the session ("authentication records"). Every
sign-in of any kind into a session is also stamped here, from Django's `user_logged_in`
signal; the stamp is what counts when allauth kept no record, which it does not for
pressing Confirm in the browser that registered or typing the emailed sign-up code. A session with neither has an
unknown sign-in time: its ID tokens carry no `auth_time`, and any `max_age` or
`prompt=login` asks again. The account's last sign-in anywhere is never borrowed (S-05):
it moves whenever the person signs in on another device.
"""
import time

from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from allauth.account.internal.flows.login import get_authentication_records

SESSION_KEY = "argonauth_signed_in_at"


def stamp_sign_in(request, user=None):
    """Note that `user` (by default the one signed in) has just signed in to this session."""
    user = user or getattr(request, "user", None)
    session = getattr(request, "session", None)
    if session is None or user is None or user.pk is None:
        return
    session[SESSION_KEY] = {"user": str(user.pk), "at": int(time.time())}


@receiver(user_logged_in, dispatch_uid="argonauth.oidc.stamp_sign_in")
def _stamp_every_sign_in(sender, request, user, **kwargs):
    if request is not None:
        stamp_sign_in(request, user)


def signed_in_at(request):
    """Whole seconds since 1970 when the signed-in person last signed in or re-entered a
    password or code in this session, or None if this session cannot say."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return None
    moments = [record.get("at") for record in get_authentication_records(request, user)]
    moments = [int(moment) for moment in moments if isinstance(moment, (int, float))]
    if moments:
        return max(moments)
    # No record from allauth: the sign-ins it records nothing for. (Where it does record,
    # its record is written by the same sign-in, so the stamp would add nothing.)
    stamp = request.session.get(SESSION_KEY)
    if isinstance(stamp, dict) and stamp.get("user") == str(user.pk) and isinstance(stamp.get("at"), int):
        return stamp["at"]
    return None
