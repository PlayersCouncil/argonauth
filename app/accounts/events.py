"""The account log: one row for each sign-in and each change to an account.
Everything is recorded from signals, so no view has to remember to."""
from django.contrib.auth.signals import user_logged_in as django_logged_in
from django.db.models.signals import pre_save
from django.dispatch import receiver

from allauth.account import signals as account_signals
from allauth.mfa import signals as mfa_signals
from allauth.socialaccount import signals as social_signals

from . import notices, recognised, signout  # (also registers its receiver for completed sign-ins)
from .models import AccountEvent, User


# Far more than any line written here needs (an admin's reason is at most 200 characters,
# an address at most 254): only a bound against the absurd
DETAIL_MAX = 4000


def record(user, kind, detail="", request=None):
    ip = ""
    if request is not None:
        try:
            from argonauth.ratelimit import client_ip

            ip = client_ip(request)
        except Exception:  # noqa: BLE001  (never let the log break the action it records)
            ip = ""
    AccountEvent.objects.create(user=user, kind=kind, detail=str(detail)[:DETAIL_MAX], ip=ip[:45])


@receiver(django_logged_in)
def _signed_in(sender, request, user, **kwargs):
    record(user, "signed_in", request=request)


@receiver(account_signals.authentication_step_completed)
def _step_completed(sender, request, user, method, **kwargs):
    """The right password, before any second step. Followed by "signed_in" when the
    sign-in completes: one without the other is someone stuck at the two-factor step,
    which is what an admin checks before removing two-factor (README, Admin Tasks)."""
    if method == "password":
        record(user, "password_accepted", request=request)


@receiver(account_signals.user_signed_up)
def _signed_up(sender, request, user, **kwargs):
    record(user, "signed_up", request=request)
    # At most two sign-ups wait on one unverified address: this one may push out an older
    from . import emails

    if user.email:
        emails.drop_older_waiting_sign_ups(user.email, keep=user)


@receiver(account_signals.password_changed)
def _password_changed(sender, request, user, **kwargs):
    record(user, "password_changed", request=request)
    notices.note(user, notices.PASSWORD)
    # No browser stays recognised for the account across a new password (Decision 8), and
    # no sign-in begun with the old one can be finished (audit N5-L3-03)
    recognised.forget(user)
    signout.half_finished(user, keep=_own_session(request))


@receiver(account_signals.password_set)
def _password_set(sender, request, user, **kwargs):
    record(user, "password_set", request=request)
    recognised.forget(user)


@receiver(account_signals.password_reset)
def _password_reset(sender, request, user, **kwargs):
    record(user, "password_reset", request=request)
    notices.note(user, notices.PASSWORD)
    # Whatever wrong passwords were counted against this account's names are forgotten:
    # the person has just proved they are the owner (accounts/throttle.py)
    from . import throttle

    throttle.forget(request, user)
    recognised.forget(user)
    signout.half_finished(user, keep=_own_session(request))


def _own_session(request):
    session = getattr(request, "session", None)
    return session.session_key if session is not None else None


@receiver(account_signals.email_confirmed)
def _email_confirmed(sender, request, email_address, **kwargs):
    record(email_address.user, "email_verified", email_address.email, request)
    # The claims say whether the address is confirmed (email_verified)
    notices.note(email_address.user, notices.ACCOUNT)


@receiver(account_signals.email_added)
def _email_added(sender, request, user, email_address, **kwargs):
    record(user, "email_added", email_address.email, request)


@receiver(account_signals.email_removed)
def _email_removed(sender, request, user, email_address, **kwargs):
    record(user, "email_removed", email_address.email, request)


@receiver(account_signals.email_changed)
def _email_changed(sender, request, user, from_email_address, to_email_address, **kwargs):
    old = from_email_address.email if from_email_address else ""
    record(user, "primary_email_changed", f"{old} -> {to_email_address.email}", request)
    notices.note(user, notices.ACCOUNT)


@receiver(social_signals.social_account_added)
def _login_connected(sender, request, sociallogin, **kwargs):
    record(sociallogin.user, "login_connected", sociallogin.account.provider, request)


@receiver(social_signals.social_account_removed)
def _login_removed(sender, request, socialaccount, **kwargs):
    record(socialaccount.user, "login_removed", socialaccount.provider, request)


@receiver(mfa_signals.authenticator_added)
def _authenticator_added(sender, request, user, authenticator, **kwargs):
    record(user, "two_factor_added", authenticator.type, request)


@receiver(mfa_signals.authenticator_removed)
def _authenticator_removed(sender, request, user, authenticator, **kwargs):
    record(user, "two_factor_removed", authenticator.type, request)


@receiver(mfa_signals.authenticator_used)
def _authenticator_used(sender, request, user, authenticator, **kwargs):
    # A recovery code is used when the authenticator is lost, or by someone who found the codes
    if authenticator.type == authenticator.Type.RECOVERY_CODES:
        record(user, "recovery_code_used", request=request)


@receiver(pre_save, sender=User)
def _profile_changed(sender, instance, **kwargs):
    """Names and language, whoever changed them (the profile page, the admin, a command)."""
    if instance._state.adding:
        return
    before = User.objects.filter(pk=instance.pk).values("username", "display_name", "language", "is_active").first()
    if not before:
        return
    changed = False
    for field in ("username", "display_name", "language"):
        if before[field] != getattr(instance, field):
            record(instance, f"{field}_changed", f"{before[field]} -> {getattr(instance, field)}")
            changed = True
    if before["is_active"] != instance.is_active:
        record(instance, "enabled" if instance.is_active else "disabled")
        if instance.is_active:
            changed = True  # switched on again: the sites are sent its claims, as they are now
        else:
            # Sessions, app tokens and recognised browsers all end, and the sites are told
            # `signed-out` as well as `disabled`: `disabled` is not sent once the account is
            # on again, `signed-out` always is, so "untick Active, save, tick it again" reaches
            # a site that missed the first call too (W-11)
            from . import signout

            signout.everywhere(instance, signout.SWITCHED_OFF)
            notices.note(instance, notices.DISABLED)
    if changed:
        notices.note(instance, notices.ACCOUNT)  # the other sites keep a copy of these (accounts/notices.py)


def end_sessions(user):
    """Sign the account out everywhere. A disabled account's sessions are refused anyway,
    but left alone they would come back to life when the account is enabled again:
    including a session belonging to whoever it was disabled to keep out.
    (Found by the browser test for ADM-05/06.)"""
    from allauth.usersessions.models import UserSession

    for session in UserSession.objects.filter(user=user):
        session.end()
