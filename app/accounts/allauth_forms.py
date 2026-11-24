"""Subclasses of allauth's own forms. Kept apart from forms.py, which allauth
imports while its own forms module is still loading (ACCOUNT_SIGNUP_FORM_CLASS)."""
import time

from django import forms
from django.conf import settings
from django.core import signing
from django.utils.translation import gettext_lazy as _

from allauth.account.adapter import get_adapter
from allauth.account.forms import ChangePasswordForm as AllauthChangePasswordForm
from allauth.account.forms import LoginForm as AllauthLoginForm
from allauth.account.forms import ResetPasswordForm as AllauthResetPasswordForm
from allauth.account.forms import SignupForm as AllauthSignupForm
from allauth.socialaccount.forms import SignupForm as AllauthSocialSignupForm

from . import emails


class LoginForm(AllauthLoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["login"].label = _("Username or email")


class TakenMeansVerified:
    """For both sign-up forms: an address is "already someone's" only if an account has
    verified it. One that somebody merely typed stops nobody (accounts/emails.py)."""

    def validate_unique_email(self, value):
        self.account_already_exists = emails.verified_owner(value) is not None
        return get_adapter().validate_unique_email(value)


class SocialSignupForm(TakenMeansVerified, AllauthSocialSignupForm):
    pass


class ResetPasswordForm(AllauthResetPasswordForm):
    """A reset link goes to the account that has verified the address (or to a sign-up
    still waiting for its first verification), never to an account that only typed it."""

    def clean_email(self):
        email = get_adapter().clean_email(self.cleaned_data["email"].lower())
        self.users = [user for user in emails.accounts_for_sign_in(email) if user.is_active]
        return self.cleaned_data["email"]


class ChangePasswordForm(AllauthChangePasswordForm):
    def clean_oldpassword(self):
        # Checked the way a sign-in is, so that wrong guesses here count toward the same
        # five-per-account lockout. allauth compares the password directly, which gave
        # whoever held a signed-in browser five guesses a minute for ever (audit R-26).
        if not get_adapter().reauthenticate(self.user, self.cleaned_data.get("oldpassword", "")):
            raise get_adapter().validation_error("enter_current_password")
        return self.cleaned_data["oldpassword"]


_stamp = signing.TimestampSigner(salt="argonauth.signup.rendered")


class SignupForm(TakenMeansVerified, AllauthSignupForm):
    """Sign-up, refusing forms that come back faster than a person could fill them.

    The form carries a signed note of when it was drawn. One returned sooner
    than SIGNUP_MIN_SECONDS later, or with the note missing, forged or stale,
    is treated exactly like a filled honeypot: the sender sees the normal
    "check your email" page, and nothing is created or sent.
    """

    rendered = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rendered"].initial = _stamp.sign("signup")

    def _came_back_too_fast(self):
        minimum = settings.SIGNUP_MIN_SECONDS
        if not minimum:
            return False
        value = self.cleaned_data.get("rendered") or ""
        try:
            _stamp.unsign(value, max_age=settings.SIGNUP_MAX_SECONDS)
        except signing.BadSignature:  # missing, forged, or older than the maximum
            return True
        drawn_at = signing.b62_decode(value.rsplit(":", 2)[1])
        return time.time() - drawn_at < minimum

    def try_save(self, request):
        if self._came_back_too_fast():
            return None, get_adapter().respond_email_verification_sent(request, None)
        return super().try_save(request)
