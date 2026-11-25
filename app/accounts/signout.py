"""Signing an account out of everything, in one place."""
from . import recognised


def everywhere(user):
    """End every session of the account and every token an app holds for it, and forget
    the browsers recognised for it. For the moments when someone else may be signed in:
    an admin's remedies, switching the account off, erasure. Call it inside the same
    transaction as the change it goes with."""
    from allauth.idp.oidc.models import Token

    from .events import end_sessions

    end_sessions(user)
    Token.objects.filter(user=user).delete()
    recognised.forget(user)
