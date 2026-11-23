from django.conf import settings
from django.utils import translation

from allauth.account.adapter import DefaultAccountAdapter

from . import verification
from .reserved import check_username_available


class AccountAdapter(DefaultAccountAdapter):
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
