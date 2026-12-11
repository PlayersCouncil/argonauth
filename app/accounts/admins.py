"""Making a staff account that can actually sign in: one with a verified email address,
which Django's own `createsuperuser` does not give it. Used by `manage.py create_admin`
(any admin after the first) and by the first admin made at start (accounts/first_admin.py)."""
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction

from allauth.account.models import EmailAddress

from .models import User
from .reserved import check_username_available
from .validators import username_charset


class Refused(Exception):
    """Why the account was not made, in words for whoever asked."""


def create_admin(username, email, *, password=None, display_name=None):
    """A new staff account with `email` as its one, verified address.

    With `password` None the account has no password yet: its owner chooses one at a
    password link (accounts/first_admin.py prints one). Either way the admin stays closed
    to the account until it has switched on two-factor sign-in.
    """
    email = email.strip().lower()
    try:
        username_charset(username)
        check_username_available(username)
    except ValidationError as e:
        raise Refused("; ".join(e.messages))
    if EmailAddress.objects.filter(email=email, verified=True).exists():
        raise Refused(f"{email} already belongs to an account.")
    user = User(username=username, email=email, display_name=display_name or username)
    if password is not None:
        try:
            validate_password(password, user)
        except ValidationError as e:
            raise Refused("; ".join(e.messages))
    with transaction.atomic():
        user.is_staff = user.is_superuser = True
        if password is None:
            user.set_unusable_password()
        else:
            user.set_password(password)
        user.save()
        EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user
