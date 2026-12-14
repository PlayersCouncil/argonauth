import logging

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.utils.translation import ngettext

from allauth.account.internal.userkit import get_user_by_username

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core import context as allauth_context

from argonauth.ratelimit import address_key, allow, client_ip

from . import emails, recognised, throttle, verification
from .reserved import check_username_available


log = logging.getLogger(__name__)


def accounts_signing_in(credentials):
    """The account a sign-in attempt is aimed at; empty if what was typed belongs to
    nobody. More than one only for an address that several unfinished sign-ups typed
    and nobody has verified (accounts/emails.py)."""
    email, username = credentials.get("email"), credentials.get("username")
    found = emails.accounts_for_sign_in(email) if email else []
    if not found and username:
        user = get_user_by_username(username)
        found = [user] if user else []
    return found


def _seconds(n):
    return ngettext("%(n)d second", "%(n)d seconds", n) % {"n": n}


class AccountAdapter(DefaultAccountAdapter):
    error_messages = {
        **DefaultAccountAdapter.error_messages,
        # allauth's "Too many failed login attempts. Try again later.", where it is shown
        # without passing through validation_error below (wrong emailed codes)
        "too_many_login_attempts": gettext_lazy("Too many tries. Wait a few minutes and try again."),
        # allauth's "Please type your current password." for a wrong one read as if the box
        # had been left empty (third pass U3-10)
        "enter_current_password": gettext_lazy("That isn't your current password."),
    }

    # A wrong password, in each of the forms that check one
    WRONG_PASSWORD = ("username_password_mismatch", "email_password_mismatch", "incorrect_password", "enter_current_password")

    def validation_error(self, code, *args):
        if code == "too_many_login_attempts":
            # Raised by allauth for too many wrong second-factor codes. Its own sentence
            # ("Too many failed login attempts. Try again later.") gave no time, and people kept trying
            wait = settings.LOCKOUT_SECONDS
            how_long = (
                ngettext("%(n)d minute", "%(n)d minutes", wait // 60) % {"n": wait // 60}
                if wait >= 60
                else ngettext("%(n)d second", "%(n)d seconds", wait) % {"n": wait}
            )
            # (also for asking for emailed codes too often, so the words fit both)
            return ValidationError(_("Too many tries. Wait %(time)s and try again.") % {"time": how_long}, code=code)
        error = super().validation_error(code, *args)
        wait = getattr(allauth_context.request, "argonauth_password_wait", None)
        if code in self.WRONG_PASSWORD and wait:
            # This wrong password has started a wait: said now, not at the next try (third pass U3-01)
            wait["done"] = _("%(wrong)s You can try again now.") % {"wrong": error.message}
            return ValidationError(
                _("%(wrong)s Try again in %(time)s.") % {"wrong": error.message, "time": _seconds(wait["seconds"])}, code=code
            )
        return error

    # --- Wrong passwords ---------------------------------------------------------
    # A wait that grows with each wrong password, counted by the name typed and where it
    # was typed from: accounts/throttle.py has the rules and the reasons. Every password
    # check on the site comes through `authenticate` here (sign-in; `reauthenticate`, which
    # "Confirm It's You" and Change Password use; the "you already have an account" page;
    # the password on a confirmation link opened elsewhere). The attempt is taken before
    # the hash and given back if the password is right.
    def _wait_error(self, seconds, network=None):
        how_long = _seconds(seconds)
        # First of all: this password was not looked at. "Too many wrong passwords" alone
        # read as "and this one was wrong too", to someone typing the right one (U3-01)
        if network == throttle.SIGNED_IN:
            # Someone signed in, asked for their password again: not a sign-in (fifth pass U5-07)
            sentence = _("We haven't checked that password. Too many passwords have been checked from your network in the last minute. Try again in %(time)s.")
        elif network == throttle.CHECKS:
            # Every password check counts here, right ones too: ten people signing in at a
            # venue reach it with nothing wrong at all, so nothing about wrong passwords (W-07)
            sentence = _("We haven't checked that password. Too many sign-ins have come from your network. Try again in %(time)s.")
        elif network:
            # Said as it is: on a shared connection (a venue, a campus) these were probably
            # someone else's wrong passwords, and "you got it wrong" would be untrue
            sentence = _("We haven't checked that password. Too many wrong passwords have come from your network. Try again in %(time)s.")
        else:
            sentence = _("We haven't checked that password. Too many wrong passwords. Try again in %(time)s, or use \"Forgot your password?\".")
        return ValidationError(sentence % {"time": how_long}, code="too_many_login_attempts")

    def _say_wait(self, request, seconds, refused):
        # For the page: the sentence counts down and the button waits (static/argonauth.js,
        # button[data-countdown]); on a refusal the password stays in its box (accounts/allauth_forms.py)
        request.argonauth_password_wait = {
            "seconds": seconds,
            # "0 seconds" to "N seconds", in the page's language, for the sentence to count down with
            "words": "|".join(_seconds(n) for n in range(seconds + 1)),
            # ...and what the sentence becomes when the count reaches 0, in place of "Try again
            # in 0 seconds" (U4-05). For a wrong password that started the wait, validation_error
            # puts its own words first.
            "done": _("We haven't checked that password. You can try again now."),
            "refused": refused,
        }

    def pre_authenticate(self, request, **credentials):
        # Takes the attempt (throttle.begin) or is refused at once, before any hashing and
        # without anything counted. allauth's own count of failed sign-ins is not used for
        # passwords (so no call to super).
        try:
            self._attempt = throttle.begin(request, credentials)
        except throttle.Waiting as waiting:
            self._say_wait(request, waiting.seconds, refused=True)
            if waiting.network:
                log.warning("Sign-in refused: too many passwords from %s", address_key(client_ip(request)))
            raise self._wait_error(waiting.seconds, network=waiting.network)

    def authenticate(self, request, **credentials):
        self._attempt = None
        user = super().authenticate(request, **credentials)
        if user is not None and self._attempt is not None:
            self._attempt.right()
            # The name it was typed with is the one the browser will be recognised at, if
            # this becomes a completed sign-in (accounts/recognised.py)
            recognised.note_name(request, user, throttle.identifier(credentials))
        return user

    def logout(self, request):
        # Recognised browsers outlive sign-out. Said on the page that follows, with a button
        # to forget this one (Ketura's Decision 13; templates/account/login.html)
        browser = recognised.this_browser(request) if request.path == reverse("account_logout") else None
        super().logout(request)
        if browser is not None and getattr(request, "session", None) is not None:
            request.session[self.SIGNED_OUT_RECOGNISED] = True

    SIGNED_OUT_RECOGNISED = "argonauth_signed_out_recognised"

    def authentication_failed(self, request, **credentials):
        seconds = self._attempt.wrong() if self._attempt is not None else 0
        if seconds:
            self._say_wait(request, seconds, refused=False)
        # In the account log, so that "was that me?" can be answered. Bounded by the waits:
        # once they reach a minute, at most one a minute for each place it is tried from.
        from .events import record

        for user in accounts_signing_in(credentials)[:1]:
            # ...and by this, so that guesses from many places cannot fill the log either
            if allow("wrong-password-logged", user.pk, 5, 300):
                record(user, "wrong_password", request=request)

    # --- "Enter your password again" ------------------------------------------------
    def get_reauthentication_methods(self, user):
        """An emailed code stands in for the password only on an account that has none
        (one made with Discord or Google). Offered to everyone, as allauth does, it let a
        signed-in browser plus the mailbox switch off two-factor without the password:
        the emailed two-factor reset that was decided against (audit R-16)."""
        methods = super().get_reauthentication_methods(user)
        if user.is_authenticated and user.has_usable_password():
            methods = [m for m in methods if m["id"] != "reauthenticate_by_code"]
        return methods

    def clean_username(self, username, shallow=False):
        username = super().clean_username(username, shallow=shallow)
        if not shallow:
            check_username_available(username)
        return username

    def save_user(self, request, user, form, commit=True):
        # Someone who registers in Polish gets a Polish account: the language the
        # pages were in is saved, not the default. (Found by the browser test for LAY-09:
        # until then every new account came out English and the pages switched back.)
        language = translation.get_language()
        if language in dict(settings.LANGUAGES):
            user.language = language
        return super().save_user(request, user, form, commit=commit)

    def add_message(self, request, level, message_template=None, *args, **kwargs):
        if message_template == "account/messages/email_confirmation_sent.txt":
            # allauth's "Confirmation email sent to X.", added exactly when its one-a-minute
            # limit let a verification mail go, for an address with an owner and one without
            # alike: noted, for the waiting page to say what happened (accounts/verification.py).
            # Shown only on Email Addresses. Everywhere else the page that follows says it in the
            # site's own words, once: shown as well, it was a second notice after Send Again
            # for a new address and none for a registered one (U2-11, Q-05), and it said
            # "sent" under "No email was sent" when the day's allowance held the mail back (Q-10).
            if request is not None:
                request.argonauth_verification_attempted = True
            if request is None or getattr(request, "argonauth_mail_held", False) or request.path != reverse("account_email"):
                return
        # "Successfully signed in as frodo" is for someone arriving at their own pages.
        # On the way through to an app nobody sees it; it then turned up days later on
        # some unrelated page (audit U-06).
        if message_template in ("account/messages/logged_in.txt", "account/messages/email_confirmed.txt"):
            from oidc.views import asking_app

            # ...including someone who registered on the way in and has just confirmed
            # their address, by the code or by the link in the same browser
            if asking_app(request) or verification.app_ahead(request):
                return
            # ...and someone whose next page is the confirmation link's own, which says both
            # (accounts/views.py, ConfirmEmail)
            if getattr(request, "argonauth_link_page_says_it", False):
                return
        super().add_message(request, level, message_template, *args, **kwargs)

    # --- Mail that a stranger can cause to be sent -------------------------------------
    # Anyone can type anyone's address into the sign-up or "forgot password" form, and
    # each time Argonauth writes to that address from the Council's. Limited here by who
    # is asking (their network address), so that one visitor cannot use the site to bury
    # somebody's inbox, and with it the sending reputation every member's verification
    # mail depends on (audit R-19). Not limited per recipient, except for the two mails
    # that only ever go to the wrong person: a limit there would let a stranger use up a
    # member's own password resets for the day.
    CAUSED_BY_STRANGERS = (
        "account/email/email_confirmation_signup", "account/email/email_confirmation",
        "account/email/password_reset_key", "account/email/unknown_account", "account/email/account_already_exists",
    )
    NEVER_WANTED_TWICE = ("account/email/unknown_account", "account/email/account_already_exists")

    def send_mail(self, template_prefix, email, context):
        # What the emails' own words need (templates/account/email/): where to write, and
        # the reset link the security notices point to (audit U-41)
        context = {
            "site_url": settings.SITE_URL,
            "contact_email": settings.CONTACT_EMAIL,
            "reset_url": settings.SITE_URL + reverse("account_reset_password"),
            **context,
        }
        if template_prefix == "account/email/email_confirmation" and context.get("user") is not None:
            # Also sent for the person's own sign-up (sent again, or at sign-in): that account
            # has no verified address yet. One that has is adding this address (audit U-27).
            from allauth.account.models import EmailAddress

            context["adding"] = EmailAddress.objects.filter(user=context["user"], verified=True).exists()
        if template_prefix in self.CAUSED_BY_STRANGERS:
            request = self.request or allauth_context.request
            if request is not None and not allow("mail-caused", address_key(client_ip(request)), *settings.MAIL_CAUSED_PER_ADDRESS):
                # Said on the page, and in the log with the address: the page that follows
                # would otherwise tell them to look in their spam folder for a mail that never
                # went, and on a shared connection (a venue, a campus) it was probably someone
                # else who used the day's allowance up (re-check S-09). The same words whether
                # or not the address typed has an account: a mail of some kind goes for both.
                log.warning(
                    "Not sending %s: %s has caused too much mail today", template_prefix, address_key(client_ip(request))
                )
                self._held_back(request, template_prefix)
                return
            if request is not None and hasattr(request, "session"):
                request.session.pop(self.HELD_BACK, None)
            if template_prefix in self.NEVER_WANTED_TWICE and not allow("mail-unwanted", email.lower(), *settings.UNWANTED_MAIL_PER_RECIPIENT):
                return
        if template_prefix == "account/email/unknown_account":
            # Read only by whoever has the mailbox, so it may say what the page may not: that a
            # sign-up for this address is waiting to be confirmed (accounts/allauth_forms.py,
            # ResetPasswordForm; M4-03)
            request = self.request or allauth_context.request
            context["sign_up_waiting"] = bool(getattr(request, "argonauth_sign_up_waiting", False))
        if getattr(self, "_code_for_this_mail", ""):
            context = {
                **context,
                "browser_code": self._code_for_this_mail,
                "browser_code_minutes": verification.CODE_LIFETIME // 60,
                "app_ahead": verification.app_ahead(request) if request is not None else "",
            }
        # allauth's own send_mail, except that the mail is sent after the page has answered
        # (argonauth/mailout.py: how long a page takes must not show whether a mail went, W-04)
        from django.contrib.sites.shortcuts import get_current_site

        from argonauth import mailout

        request = allauth_context.request
        context = {"request": request, "email": email, "current_site": get_current_site(request), **context}
        mailout.send(self.render_mail(template_prefix, email, context), caused_by_a_stranger=template_prefix in self.NEVER_WANTED_TWICE)

    # The mail was held back. The page that follows must then say nothing about one having
    # been sent (re-check Q-10): the "verify your email" page and the password-reset page say
    # "No email was sent…" in place of "We have sent…" (their templates read what is noted
    # here), and allauth's own "Confirmation email sent" is not shown (add_message). Pages
    # without such a sentence of their own (Email Addresses, the admin) get it as a notice.
    HELD_BACK = "argonauth_mail_held_back"
    RESET_MAILS = ("account/email/password_reset_key", "account/email/unknown_account")

    def _held_back(self, request, template_prefix):
        request.argonauth_mail_held = True
        if hasattr(request, "session"):
            request.session[self.HELD_BACK] = "reset" if template_prefix in self.RESET_MAILS else "verify"
        if request.path == reverse("account_email") or request.path.startswith("/admin/"):
            messages.warning(request, self.held_back_sentence())

    @staticmethod
    def held_back_sentence():
        return _(
            "No email was sent: too many have been asked for from your network today. "
            "Try again tomorrow or from another connection, or write to %(contact)s."
        ) % {"contact": settings.CONTACT_EMAIL}

    def get_email_confirmation_url(self, request, emailconfirmation):
        """The link in a verification email. On the way into an app, it also carries which
        app, and whether this email has a code, signed so that it says only what this site
        put there: opened in another browser, the page then names the way back ("type this
        email's code in <App>"), and names the app once the address is confirmed. A name to
        show, never somewhere to go (accounts/views.py, ConfirmEmail; Q-07)."""
        url = super().get_email_confirmation_url(request, emailconfirmation)
        client_id = verification.client_ahead(request) if request is not None and hasattr(request, "session") else ""
        if client_id:
            from django.utils.http import urlencode

            note = verification.sign_link_app(emailconfirmation.email_address.pk, client_id, bool(getattr(self, "_code_for_this_mail", "")))
            url = f"{url}?{urlencode({'app': note})}"
        return url

    def send_notification_mail(self, template_prefix, user, context=None, email=None):
        # The security notices name the account they are about (templates/account/email/base_notification.txt)
        super().send_notification_mail(template_prefix, user, {**(context or {}), "pc_account": user}, email)

    def get_http_user_agent(self, request):
        # Printed in security emails ("a new sign-in from ..."): what a browser claims to
        # be, cut to a line of ordinary characters
        claimed = super().get_http_user_agent(request)
        return "".join(ch if ch.isprintable() and ord(ch) < 127 else "?" for ch in claimed)[:200]

    def send_confirmation_mail(self, request, emailconfirmation, signup):
        # The same email as ever, plus a code for someone on their way into an app
        # (accounts/verification.py). send_mail adds it to what the template is given.
        self._code_for_this_mail = verification.code_for_email(request, emailconfirmation.email_address)
        try:
            super().send_confirmation_mail(request, emailconfirmation, signup)
            if request is not None:
                request.argonauth_verification_mail_sent = True
        finally:
            self._code_for_this_mail = ""

    def respond_email_verification_sent(self, request, user):
        # Remember whose email this browser is waiting on, for the "Send Again" button
        # on the page it is about to see (accounts/verification.py)
        verification.waiting_on(request, user)
        if user is not None and request.path == reverse("account_login"):
            # The right password, but the address is not verified yet: the page that follows
            # says "we have sent you an email" and nothing about why they are not signed in
            # (audit U-16). Whether a fresh link went out depends on the one-a-minute limit.
            if getattr(request, "argonauth_mail_held", False):
                messages.info(request, _("You can't sign in until your email address is confirmed."))
            elif getattr(request, "argonauth_verification_mail_sent", False):
                messages.info(request, _("You can't sign in until your email address is confirmed, so we've sent you the link again."))
            else:
                messages.info(request, _("You can't sign in until your email address is confirmed. Follow the link in the email we sent you."))
        return super().respond_email_verification_sent(request, user)
