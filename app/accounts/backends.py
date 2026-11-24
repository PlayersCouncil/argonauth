from allauth.account.auth_backends import AuthenticationBackend

from .adapter import accounts_signing_in


class SignInBackend(AuthenticationBackend):
    """allauth's backend, checking one password against one account.

    allauth tries what was typed as an email address, then as a username, then the email
    again: up to three slow hashes for one wrong password, and a different number for a
    name that exists than for one that does not (audit R-01, R-24). Here the account is
    found once, by the same rule the lockout counts by (adapter.accounts_signing_in), and
    its password is checked once. allauth hashes once itself when there is no account.
    """

    def _authenticate(self, request, **credentials):
        for user in accounts_signing_in(credentials):
            if self._check_password(user, credentials.get("password") or ""):
                return user
        return None
