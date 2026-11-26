"""Subclasses of allauth's own forms. Kept apart from forms.py, which allauth
imports while its own forms module is still loading (ACCOUNT_SIGNUP_FORM_CLASS)."""
import hashlib
import secrets
import time

from django import forms
from django.conf import settings
from django.core import signing
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from allauth.account.adapter import get_adapter
from allauth.account.forms import ChangePasswordForm as AllauthChangePasswordForm
from allauth.account.forms import LoginForm as AllauthLoginForm
from allauth.account.forms import ResetPasswordForm as AllauthResetPasswordForm
from allauth.account.forms import SignupForm as AllauthSignupForm
from allauth.socialaccount.forms import SignupForm as AllauthSocialSignupForm

from . import emails
from .validators import USERNAME_HINT


class LoginForm(AllauthLoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["login"].label = _("Username Or Email")

    def clean(self):
        try:
            return super().clean()
        finally:
            wait = getattr(self.request, "argonauth_password_wait", None)
            if wait and wait.get("refused"):
                # The password was not checked at all (a wait was running: accounts/throttle.py),
                # and the page says to try again in a few seconds: so it is still in its box
                # when the form comes back, as on a sign-up form that was only too quick.
                # (On a phone the box came back empty with the keyboard closed.)
                self.fields["password"].widget.render_value = True


class TakenMeansVerified:
    """For both sign-up forms: an address is "already someone's" only if an account has
    verified it. One that somebody merely typed stops nobody (accounts/emails.py).

    Also for both: the username's rules are under its box from the start (they used to
    appear only as an error, after a failed try that had also emptied the password boxes)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "username" in self.fields:
            self.fields["username"].help_text = format_lazy("{} {}", USERNAME_HINT, _("You sign in with this."))
            self.fields["username"].error_messages["min_length"] = USERNAME_HINT
            self.fields["username"].error_messages["max_length"] = USERNAME_HINT

    def validate_unique_email(self, value):
        self.account_already_exists = emails.verified_owner(value) is not None
        return get_adapter().validate_unique_email(value)

    def note_for_waiting_page(self, request, kind=None):
        """What the "we have sent you an email" page needs when no account is made: the
        address as this form cleaned it (a read-only box is not posted by a browser: Q-06),
        and whether the address has an owner ("taken") or the form was a bot's ("decoy").
        Read by accounts/verification.py, waiting_on."""
        request.argonauth_signup_email = (self.cleaned_data.get("email") or "").strip()
        request.argonauth_signup_display_name = self.cleaned_data.get("display_name") or ""
        request.argonauth_signup_kind = kind or ("taken" if getattr(self, "account_already_exists", False) else "decoy")

    def try_save(self, request):
        from allauth.account import app_settings

        honeypot = app_settings.SIGNUP_FORM_HONEYPOT_FIELD
        self.note_for_waiting_page(request, "decoy" if honeypot and self.cleaned_data.get(honeypot) else None)
        return super().try_save(request)


class SocialSignupForm(TakenMeansVerified, AllauthSocialSignupForm):
    """The form after a first sign-in with a provider. Where the provider gave an email
    address, that is the account's address and the box cannot be changed: someone who
    could type a stranger's address here got an account that their own provider login
    kept opening, waiting for the stranger to confirm the address onto it (re-check S-03).
    Other addresses are added from Email Addresses once the account exists. A provider
    that gives no address leaves the box to be filled in."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "email" in self.fields and self.initial.get("email"):
            # A disabled field takes its value from `initial`, whatever is posted
            self.fields["email"].disabled = True
            self.fields["email"].help_text = _("From %(provider)s. You can add other addresses once the account exists.") % {
                "provider": self.sociallogin.provider.name
            }

    def try_save(self, request):
        # Where the provider sign-in was heading (an app's sign-in request, say): this form
        # carries no `next` of its own, and without it a sign-up on the way into an app got
        # no code and its link named no app (M4-06; verification._onward). Only a path of this
        # site, as allauth's own `next` is.
        onward = self.sociallogin.state.get("next") or ""
        if onward and get_adapter().is_safe_url(onward):
            request.argonauth_onward = onward
        return super().try_save(request)


class ResetPasswordForm(AllauthResetPasswordForm):
    """A reset link goes to the account that has verified the address, never to an account
    that only typed it. Where nobody has verified the address, it goes to the sign-up this
    same browser is waiting on, if that is for this address, and otherwise to nobody (the
    "no account uses this address, register here" mail goes instead). Anyone can sign up
    with someone else's address: a reset sent to whichever sign-up is newest handed the
    mailbox's owner an account a stranger had named (third pass, Q-08)."""

    def clean_email(self):
        from allauth.core import context

        from . import verification

        email = get_adapter().clean_email(self.cleaned_data["email"].lower())
        owner = emails.verified_owner(email)
        if owner:
            users = [owner.user]
        else:
            waiting = (getattr(context.request, "session", None) or {}).get(verification.SESSION_KEY) or {}
            unfinished = emails.unverified_only_accounts(email)
            users = [user for user in unfinished if str(user.pk) == waiting.get("user")]
            if unfinished and not users and context.request is not None:
                # From another browser (the phone that opened the link, say): no reset link,
                # and the mail that goes in its place must not tell someone who has just
                # registered that no account uses the address (M4-03; adapter.send_mail)
                context.request.argonauth_sign_up_waiting = True
        self.users = [user for user in users if user.is_active]
        return self.cleaned_data["email"]


class ChangePasswordForm(AllauthChangePasswordForm):
    def clean_oldpassword(self):
        # Checked the way a sign-in is, so that wrong guesses here meet the same growing
        # wait (accounts/throttle.py). allauth compares the password directly, which gave
        # whoever held a signed-in browser five guesses a minute for ever (audit R-26).
        from allauth.core import context

        from . import throttle

        if context.request is not None:
            # Refused by the network's counts like anyone's, though signed in (throttle._plan, Q-09)
            setattr(context.request, throttle.CHANGING_PASSWORD, True)
        if not get_adapter().reauthenticate(self.user, self.cleaned_data.get("oldpassword", "")):
            raise get_adapter().validation_error("enter_current_password")
        return self.cleaned_data["oldpassword"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("oldpassword") and cleaned.get("oldpassword") == cleaned.get("password1"):
            # It "worked", sent a "password changed" email and signed every other browser out, for nothing
            self.add_error("password1", _("That's your current password. Choose a different one."))
        self._keep_what_was_not_wrong()
        return cleaned

    def _keep_what_was_not_wrong(self):
        """When the form comes back, the boxes that were not wrong keep what was typed, so that
        a wrong current password or a mismatch does not mean typing three passwords again
        (U4-03, M4-05). Django empties every password box on a redisplay. The page is never
        stored by a browser or proxy (argonauth/middleware.py: Cache-Control: no-store)."""
        from allauth.core import context

        wait = getattr(context.request, "argonauth_password_wait", None) or {}
        keep = {"oldpassword", "password1", "password2"} - set(self.errors)
        if "password1" in self.errors:
            keep.discard("password2")  # it was to match a password that is not allowed
        if wait.get("refused"):
            keep.add("oldpassword")  # not checked at all, and the page says to try again shortly
        for name in keep:
            self.fields[name].widget.render_value = True


_stamp = signing.TimestampSigner(salt="argonauth.signup.rendered")


def _new_stamp():
    # Each one different. The signer's time is to the second and a stamp works once, so
    # without the random part two people who opened the page in the same second would
    # hold the same stamp, and the second to register would be told theirs was stale.
    return _stamp.sign(secrets.token_urlsafe(9))


class SignupForm(TakenMeansVerified, AllauthSignupForm):
    """Sign-up, with a form that cannot be sent back faster than a person could fill it.

    The form carries a signed note of when it was drawn. One returned sooner than
    SIGNUP_MIN_SECONDS later, with the note older than SIGNUP_MAX_SECONDS, or with a note
    that was already used for a sign-up, is shown again with a sentence saying so and a
    fresh note: pressing Register again is enough. (Until the audit of 2026-11-23 such
    a form was answered with the "check your email" page and nothing was made, which is
    right for the hidden honeypot field and wrong for this: a password manager fills
    the form in under two seconds, and people leave tabs open overnight.)
    """

    rendered = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rendered"].initial = _new_stamp()
        if not self.is_bound:
            from allauth.core import context

            from . import verification

            # Register Again, after this browser's sign-up was replaced by a newer one: the
            # address and display name as they were typed. Not the username, which may be
            # what has to change (U4-08).
            for name, value in verification.typed_before_replaced(context.request).items():
                if name in self.fields and value:
                    self.initial[name] = value

    def _stamp_fault(self):
        """None, or which sentence to show."""
        if not settings.SIGNUP_MIN_SECONDS:
            return None
        value = self.data.get("rendered") or ""
        try:
            _stamp.unsign(value, max_age=settings.SIGNUP_MAX_SECONDS)
        except signing.BadSignature:  # missing, forged, or older than the maximum
            return "stale"
        if cache.get(_used_key(value)):
            return "stale"
        drawn_at = signing.b62_decode(value.rsplit(":", 2)[1])
        return "fast" if time.time() - drawn_at < settings.SIGNUP_MIN_SECONDS else None

    def clean(self):
        cleaned = super().clean()
        fault = self._stamp_fault()
        if fault:
            if fault == "stale":
                # A new note in place of the old one; it is old enough by the time a person reads this
                self.data = self.data.copy()
                self.data["rendered"] = _new_stamp()
            self.add_error(None, self.STAMP_MESSAGES[fault])
            if set(self.errors) == {"__all__"}:
                # Nothing is wrong with what was typed, and the sentence says "press Register
                # again": so the passwords are still in their boxes when the form comes back.
                # (Django empties password boxes on every redisplay; pressing Register again
                # then answered "This field is required." twice.)
                for name in ("password1", "password2"):
                    self.fields[name].widget.render_value = True
        return cleaned

    STAMP_MESSAGES = {
        "fast": _("That was quick! Please check your details and press Register again."),
        "stale": _("This page had been open for a while. Please check your details and press Register again."),
    }

    def try_save(self, request):
        # One note, one sign-up: a note cannot be fetched once and used for a stream of them
        value = self.data.get("rendered") or ""
        if settings.SIGNUP_MIN_SECONDS and not cache.add(_used_key(value), 1, settings.SIGNUP_MAX_SECONDS):
            self.note_for_waiting_page(request, "decoy")
            return None, get_adapter().respond_email_verification_sent(request, None)
        if getattr(self, "account_already_exists", False):
            # No account is made for an address that has one, so no password is hashed,
            # and the answer would come back a tenth of a second sooner than for a new
            # address. Hash it anyway and throw the result away (audit R-24).
            make_password(self.cleaned_data.get("password1") or "")
        try:
            with transaction.atomic():
                return super().try_save(request)
        except IntegrityError:
            # Two forms for the same username arrived in the same instant: both passed the
            # "is it free?" check and the database let one in. The other is told so (it
            # used to get a server error), with its note freed for the next try.
            cache.delete(_used_key(value))
            messages.error(request, _("That username was taken a moment ago. Choose another."))
            return None, redirect(request.get_full_path())


def _used_key(stamp):
    return "signup-stamp-used:" + hashlib.sha256(stamp.encode()).hexdigest()
