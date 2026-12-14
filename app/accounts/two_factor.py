"""Removing someone's two-factor sign-in for them (Ketura, 2026-11-22).

Someone who has lost both their authenticator and their recovery codes cannot
get back in by themselves: there is no emailed reset. An admin removes it, from
the account's page in the admin or with `manage.py remove_two_factor`, always
with a reason. What to check before doing so is in the README (Admin Tasks).
"""
import logging

from django.conf import settings
from argonauth.mailout import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from allauth.mfa.models import Authenticator

from .events import record

# For makemessages, which cannot see through tell()'s variable
_SUBJECTS = (gettext_noop("Two-Factor Authentication Was Removed From Your Account"), gettext_noop("Your Password Was Changed By An Admin"))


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


def tell(user, subject, template, context=None, to=None):
    """Email a person, in their language, about something an admin did to their account.
    `subject` in English: it is translated here. `to`: the addresses to write to, when
    not (only) the account's own, as when the address itself is what was replaced."""
    to = [address for address in (to or [user.email]) if address]
    if not to:
        return
    with translation.override(user.language):
        subject = settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + _(subject)
        body = render_to_string(
            template,
            {**(context or {}), "user": user, "site_url": settings.SITE_URL, "contact_email": settings.CONTACT_EMAIL},
        )
    for address in to:  # one mail each: no address is shown to the other
        send_mail(subject, body, None, [address], fail_silently=True)


# --- A second factor that cannot be read (Q-22, W-18) ---------------------------------------
# After a key mistake (ARGONAUTH_MFA_KEY changed too early, a dump from before a key change
# restored) nobody with two-factor can sign in, and only an admin can put it right. So it is
# mailed to the admins (logger "accounts.second_factor", settings.LOGGING): once a day per
# account, never per request, and with no secret in it: the account's ID and which key setting
# to look at. A stranger cannot cause it.
log = logging.getLogger("accounts.second_factor")
UNREADABLE_REPORTED = "second-factor-unreadable-reported"


def report_unreadable(user, error):
    from argonauth.ratelimit import allow

    account = getattr(user, "pk", None)
    try:
        first_today = allow(UNREADABLE_REPORTED, str(account), 1, 24 * 60 * 60)
    except Exception:  # noqa: BLE001  (the report must not be what fails)
        first_today = True
    if first_today:
        log.error("The two-factor authentication of account %s cannot be read: %s", account, error)
    else:
        log.warning("The two-factor authentication of account %s cannot be read (reported today)", account)


def unreadable_sentence():
    return _(
        "Your two-factor authentication can't be read here at the moment, so it can't be shown or changed, "
        "and signing in with it won't work until an admin has put it right. Nothing is wrong with your "
        "authenticator app or your codes. Write to %(contact)s and an admin will help."
    ) % {"contact": settings.CONTACT_EMAIL}


class UnreadableSecondFactorMiddleware:
    """A page that needs a second factor that cannot be read (the Two-Factor page, which counts
    the recovery codes left; the recovery-code pages) says so, and what to do, instead of
    failing with a server error (audit N4-K3-03). The admins are told (above). The forms that
    check a code handle it themselves (accounts/totp_forms.py)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        from django.shortcuts import render

        from .mfa_adapter import UnreadableSecondFactor

        if not isinstance(exception, UnreadableSecondFactor):
            return None
        report_unreadable(getattr(request, "user", None), exception)
        return render(request, "mfa/unreadable.html", {"sentence": unreadable_sentence()})
