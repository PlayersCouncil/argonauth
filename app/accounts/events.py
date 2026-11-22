"""The account log: one row for each sign-in and each change to an account.
Everything is recorded from signals, so no view has to remember to."""
from django.contrib.auth.signals import user_logged_in as django_logged_in
from django.db.models.signals import pre_save
from django.dispatch import receiver

from allauth.account import signals as account_signals
from allauth.mfa import signals as mfa_signals
from allauth.socialaccount import signals as social_signals
from allauth.socialaccount.models import SocialAccount

from .models import AccountEvent, User


def record(user, kind, detail="", request=None):
    ip = ""
    if request is not None:
        try:
            from argonauth.ratelimit import client_ip

            ip = client_ip(request)
        except Exception:  # noqa: BLE001  (never let the log break the action it records)
            ip = ""
    AccountEvent.objects.create(user=user, kind=kind, detail=str(detail)[:255], ip=ip[:45])


@receiver(django_logged_in)
def _signed_in(sender, request, user, **kwargs):
    record(user, "signed_in", request=request)


@receiver(account_signals.user_signed_up)
def _signed_up(sender, request, user, **kwargs):
    record(user, "signed_up", request=request)


@receiver(account_signals.password_changed)
def _password_changed(sender, request, user, **kwargs):
    record(user, "password_changed", request=request)


@receiver(account_signals.password_set)
def _password_set(sender, request, user, **kwargs):
    record(user, "password_set", request=request)


@receiver(account_signals.password_reset)
def _password_reset(sender, request, user, **kwargs):
    record(user, "password_reset", request=request)


@receiver(account_signals.email_confirmed)
def _email_confirmed(sender, request, email_address, **kwargs):
    record(email_address.user, "email_verified", email_address.email, request)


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


@receiver(pre_save, sender=User)
def _profile_changed(sender, instance, **kwargs):
    """Names and language, whoever changed them (the profile page, the admin, a command)."""
    if instance._state.adding:
        return
    before = User.objects.filter(pk=instance.pk).values("username", "display_name", "language", "is_active").first()
    if not before:
        return
    for field in ("username", "display_name", "language"):
        if before[field] != getattr(instance, field):
            record(instance, f"{field}_changed", f"{before[field]} -> {getattr(instance, field)}")
    if before["is_active"] != instance.is_active:
        record(instance, "enabled" if instance.is_active else "disabled")


@receiver(pre_save, sender=SocialAccount)
def _keep_only_what_the_privacy_page_says(sender, instance, **kwargs):
    """From a provider we keep the ID and the email address it gave us, and nothing else.

    allauth would store the provider's whole answer (Discord: username, avatar,
    locale, flags...). The privacy page promises otherwise, so it is cut down
    here, on every save, whichever code path is saving.
    """
    data = instance.extra_data or {}
    instance.extra_data = {"email": data["email"]} if data.get("email") else {}
