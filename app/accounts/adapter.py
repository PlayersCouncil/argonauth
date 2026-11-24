import unicodedata

from django.conf import settings
from django.contrib.sites.shortcuts import get_current_site
from django.utils import translation

from allauth.account.internal.userkit import get_user_by_username

from allauth.account.adapter import DefaultAccountAdapter

from argonauth.ratelimit import address_key, allow, blocked, client_ip

from . import emails, verification
from .reserved import check_username_available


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


class AccountAdapter(DefaultAccountAdapter):
    # --- Wrong passwords ---------------------------------------------------------
    # Five wrong passwords lock an ACCOUNT for five minutes, however it was named. allauth
    # counts by the text typed, so the username, each email address, and every spelling the
    # database treats as equal (FRODO, frodó) each had five guesses of their own (audit
    # R-03). A name that belongs to nobody is counted by its text, so that it behaves the same.
    def _get_login_attempts_cache_key(self, request, **credentials):
        found = accounts_signing_in(credentials)
        if found:
            return f"{get_current_site(request).domain}:account:{found[0].pk}"
        typed = credentials.get("email", credentials.get("username", ""))
        return f"{get_current_site(request).domain}:{unicodedata.normalize('NFKC', typed).casefold()}"

    # Wrong passwords from one address, whoever they were aimed at. Counted here and not in
    # allauth's "login_failed" limit, which is wiped whole (this part included) whenever
    # someone finishes a two-factor sign-in or a password reset from that address (audit R-25).
    def pre_authenticate(self, request, **credentials):
        if blocked("login-failed", address_key(client_ip(request)), *settings.LOGIN_FAILURES_PER_ADDRESS):
            raise self.validation_error("too_many_login_attempts")
        super().pre_authenticate(request, **credentials)

    def authentication_failed(self, request, **credentials):
        allow("login-failed", address_key(client_ip(request)), *settings.LOGIN_FAILURES_PER_ADDRESS)
        # In the account log, so that "was that me?" can be answered. At most five per
        # lockout period: after that the attempts are refused before they get here.
        from .events import record

        for user in accounts_signing_in(credentials)[:1]:
            record(user, "wrong_password", request=request)
        super().authentication_failed(request, **credentials)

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

    def respond_email_verification_sent(self, request, user):
        # Remember whose email this browser is waiting on, for the "Send Again" button
        # on the page it is about to see (accounts/verification.py)
        verification.waiting_on(request, user)
        return super().respond_email_verification_sent(request, user)
