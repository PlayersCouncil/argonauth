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
from django.utils.translation import gettext_noop as _noop

from allauth.mfa.models import Authenticator

from .events import record

# For makemessages, which cannot see through tell()'s variable
_SUBJECTS = (_noop("Two-Factor Authentication Was Removed From Your Account"), _noop("Your Password Was Changed By An Admin"))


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
    tell(user, "Two-Factor Authentication Was Removed From Your Account", "account/email/two_factor_removed_by_admin.txt")
    return True


def tell(user, subject, template):
    """Email a person, in their language, about something an admin did to their account.
    `subject` in English: it is translated here."""
    if not user.email:
        return
    with translation.override(user.language):
        send_mail(
            settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + _(subject),
            render_to_string(template, {"user": user, "site_url": settings.SITE_URL, "contact_email": settings.CONTACT_EMAIL}),
            None,
            [user.email],
            fail_silently=True,
        )
