"""Removing someone's two-factor sign-in for them (Ketura, 2026-11-22).

Someone who has lost both their authenticator and their recovery codes cannot
get back in by themselves: there is no emailed reset. An admin removes it, from
the account's page in the admin or with `manage.py remove_two_factor`, always
with a reason. What to check before doing so is in the README (Admin Tasks).
"""
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import translation
from django.utils.translation import gettext as _

from allauth.mfa.models import Authenticator

from .events import record


def is_on(user):
    return Authenticator.objects.filter(user=user).exclude(type=Authenticator.Type.RECOVERY_CODES).exists()


@transaction.atomic
def remove(user, by, reason):
    """Delete every authenticator and recovery code of `user`. `by` is who did it,
    as text ("admin:root", "command line"). Returns False if there was nothing to remove."""
    found = Authenticator.objects.filter(user=user)
    if not found.exists():
        return False
    found.delete()
    record(user, "two_factor_removed_by_admin", f"{by}: {reason}")
    if user.email:
        with translation.override(user.language):
            send_mail(
                settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + _("Two-factor sign-in was removed from your account"),
                render_to_string("account/email/two_factor_removed_by_admin.txt", {"user": user, "site_url": settings.SITE_URL}),
                None,
                [user.email],
                fail_silently=True,
            )
    return True
