from allauth.account.adapter import DefaultAccountAdapter

from .reserved import check_username_available


class AccountAdapter(DefaultAccountAdapter):
    def clean_username(self, username, shallow=False):
        username = super().clean_username(username, shallow=shallow)
        if not shallow:
            check_username_available(username)
        return username
