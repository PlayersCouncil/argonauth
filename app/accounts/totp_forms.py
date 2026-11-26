"""The second-factor forms: setting up an authenticator, keeping one key per session (S-18,
M2-03, Q-13); and the two that check a code, which tell the person when their second factor
cannot be read instead of failing (Q-22).

allauth makes a new authenticator key every time the set-up page is loaded. On the phone
that holds the authenticator app, a person taps "Open It In The App", the app saves the
key, and when they come back the browser has often reloaded the tab (iOS under memory
pressure, in-app browsers, Android discarding tabs): the page now holds a different key,
and the app's code is refused as if mistyped. Here the key waiting in the session is kept
until it is activated (allauth then clears it), the session ends (sign-out flushes it), or
an hour has passed (a new one is then made). It waits sealed under the second-factor key
(accounts/mfa_adapter.py), never in the clear: the session is a row of the database.

Wired in by MFA_FORMS in argonauth/settings.py.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from allauth.core import context
from allauth.mfa.base.forms import AuthenticateForm as AllauthAuthenticateForm
from allauth.mfa.base.forms import ReauthenticateForm as AllauthReauthenticateForm
from allauth.mfa.totp.forms import ActivateTOTPForm as AllauthActivateTOTPForm
from allauth.mfa.totp.internal import auth

from accounts import mfa_adapter


class ActivateTOTPForm(AllauthActivateTOTPForm):
    def __init__(self, *args, **kwargs):
        session = context.request.session
        waiting = session.get(auth.SECRET_SESSION_KEY)
        pending = mfa_adapter.open_pending(waiting)
        # allauth makes a new key on every page load and puts it in the session in the clear,
        # and on a POST takes whatever the session holds; both are replaced here
        super().__init__(*args, **kwargs)
        if pending:
            self.secret = pending
        elif self.is_bound:
            # Nothing usable was waiting (an hour passed, or the session was replaced): the
            # code is checked against a fresh key, so it is refused, and the page shows that key
            self.secret = auth.generate_totp_secret()
            self.key_replaced = True
        # The sealed key as it was (its hour counted from when it was made), or a new one
        session[auth.SECRET_SESSION_KEY] = waiting if pending else mfa_adapter.seal_pending(self.secret)

    key_replaced = False

    def clean_code(self):
        try:
            return super().clean_code()
        except ValidationError as error:
            if not self.key_replaced or error.code != "incorrect_code":
                raise
            # The app's code was right for the key it was given, which has been replaced:
            # "That code isn't right" alone sent people to retype a code that could never
            # work (M4-08)
            raise ValidationError(
                gettext(
                    "The key on this page is a new one: the one your app was given has expired. "
                    "Remove that entry from your app, add this key instead, and enter the code it shows."
                ),
                code="key_replaced",
            )


class _UnreadableIsTold:
    """A second factor that cannot be read is a refusal the person is told about, never a
    server error, and never a way in. The admins are mailed about it, with the account."""

    def clean_code(self):
        try:
            return super().clean_code()
        except mfa_adapter.UnreadableSecondFactor as error:
            from accounts.two_factor import report_unreadable

            report_unreadable(self.user, error)  # to the admins, once a day per account (W-18)
            raise ValidationError(
                gettext(
                    "Your two-factor sign-in can't be checked at the moment: it can't be read here. "
                    "The code you typed may be right. Write to %(contact)s and an admin will help."
                ) % {"contact": settings.CONTACT_EMAIL},
                code="unreadable",
            )


class AuthenticateForm(_UnreadableIsTold, AllauthAuthenticateForm):
    pass


class ReauthenticateForm(_UnreadableIsTold, AllauthReauthenticateForm):
    pass
