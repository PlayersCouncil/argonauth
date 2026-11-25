"""The authenticator set-up form, keeping one key per session (S-18, M2-03).

allauth makes a new authenticator key every time the set-up page is loaded. On the phone
that holds the authenticator app, a person taps "Open It In The App", the app saves the
key, and when they come back the browser has often reloaded the tab (iOS under memory
pressure, in-app browsers, Android discarding tabs): the page now holds a different key,
and the app's code is refused as if mistyped. Here the key waiting in the session is kept
until it is activated (allauth then clears it) or the session ends (sign-out flushes it).
Wired in by MFA_FORMS in argonauth/settings.py:

    MFA_FORMS = {"activate_totp": "accounts.totp_forms.ActivateTOTPForm"}
"""
from allauth.core import context
from allauth.mfa.totp.forms import ActivateTOTPForm as AllauthActivateTOTPForm
from allauth.mfa.totp.internal import auth


class ActivateTOTPForm(AllauthActivateTOTPForm):
    def __init__(self, *args, **kwargs):
        session = context.request.session
        pending = session.get(auth.SECRET_SESSION_KEY)
        super().__init__(*args, **kwargs)  # makes a new key on every page load
        if pending and self.secret != pending:
            self.secret = session[auth.SECRET_SESSION_KEY] = pending
