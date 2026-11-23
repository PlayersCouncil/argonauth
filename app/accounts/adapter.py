from django.conf import settings
from django.utils import translation

from allauth.account.adapter import DefaultAccountAdapter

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
