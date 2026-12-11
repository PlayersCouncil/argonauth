"""The first admin of an installation, made at start from two lines of docker/.env.

Nobody can be made an admin from the web, so a new installation needs one account made
for it. ARGONAUTH_ADMIN_USERNAME and ARGONAUTH_ADMIN_EMAIL name it. While the installation
has no admin, the account is made at container start (manage.py prepare) with no password,
and the container's log gives a link at which its owner chooses one. The link works once.
For as long as no password has been chosen, every start prints a fresh link, so a link
that was lost or ran out is replaced by restarting the container.

With an admin in place the two lines do nothing: further admins are made with
`manage.py create_admin`. They act again only if the installation is ever left with no
admin at all, which is the situation they exist for.
"""
from django.conf import settings
from django.urls import reverse

from allauth.account.forms import default_token_generator
from allauth.account.utils import user_pk_to_url_str

from .admins import Refused, create_admin
from .models import User


def password_link(user):
    """The address at which `user` chooses a password: the one a "forgot my password" mail
    would carry. It stops working once used, and after settings.PASSWORD_RESET_TIMEOUT."""
    path = reverse(
        "account_reset_password_from_key",
        kwargs={"uidb36": user_pk_to_url_str(user), "key": default_token_generator.make_token(user)},
    )
    return settings.SITE_URL + path


def ensure():
    """Make the first admin if there is none; returns the lines to print (none when there
    is nothing to say). Raises admins.Refused when docker/.env names an account that
    cannot be made. An existing account of that name is never made an admin by this: it is
    said, and the start goes on."""
    wanted = settings.FIRST_ADMIN
    if not wanted:
        return []
    named = User.objects.filter(username__iexact=wanted["username"]).first()
    if not User.objects.filter(is_staff=True).exists():
        if named is not None:
            return [
                f"This installation has no admin. ARGONAUTH_ADMIN_USERNAME names '{named.username}', which is",
                "already an account and is not made an admin for that. Name another in docker/.env and",
                "start again, or make one with: manage.py create_admin <username> <email>",
            ]
        named = create_admin(wanted["username"], wanted["email"])
        opening = f"The first admin, '{named.username}', has been made."
    elif named is not None and named.is_staff and not named.has_usable_password() and named.last_login is None:
        opening = f"The first admin, '{named.username}', has not chosen a password yet."
    else:
        return []
    days = settings.PASSWORD_RESET_TIMEOUT // (24 * 60 * 60)
    return [
        "=" * 72,
        f"{opening} Choose its password at this address",
        f"(it works once, and for {days} days). Until it is used, the address is as good as",
        "the admin's password: keep this log to yourself.",
        "",
        f"    {password_link(named)}",
        "",
        "Then sign in and switch on Two-Factor Authentication: the admin stays closed",
        "to the account until that is done. Until a password has been chosen, every",
        "restart of this container prints a fresh address.",
        "=" * 72,
    ]
