"""Subclasses of allauth's own forms. Kept apart from forms.py, which allauth
imports while its own forms module is still loading (ACCOUNT_SIGNUP_FORM_CLASS)."""
from django.utils.translation import gettext_lazy as _

from allauth.account.forms import LoginForm as AllauthLoginForm


class LoginForm(AllauthLoginForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["login"].label = _("Username or email")
