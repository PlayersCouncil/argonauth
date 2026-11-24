"""Whose an email address is.

An address belongs to the account that has *verified* it, and to nobody until then.
allauth also treats an address that someone merely typed (on the social sign-up form or
the Email Addresses page, never verified) as that account's: it could block the real
owner from registering and receive their password reset, which put the owner inside
an account someone else had made and could still open (audit R-05).

Addresses are compared here, in Python, after the database has found candidates. The
database's own comparison ignores accents, so `exämple.com` would find `example.com`
(audit R-07).
"""
from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount


def same(a, b):
    return a.lower() == b.lower()


def _rows(email, **filters):
    rows = EmailAddress.objects.filter(email=email.lower(), **filters).select_related("user")
    return [row for row in rows.order_by("pk") if same(row.email, email)]


def verified_owner(email):
    """The EmailAddress row of the account that has verified `email`, or None."""
    return next(iter(_rows(email, verified=True)), None)


def unverified_only_accounts(email):
    """Accounts that typed `email`, have verified no address at all, and have no other way
    in: sign-ups still waiting for their first verification. Whoever can read the
    mailbox may have such an account; nobody else can use it."""
    accounts = []
    for row in _rows(email, verified=False):
        user = row.user
        if EmailAddress.objects.filter(user=user, verified=True).exists():
            continue
        if SocialAccount.objects.filter(user=user).exists():
            continue
        accounts.append(user)
    return accounts


def accounts_for_sign_in(email):
    """Whose password a sign-in by `email` is checked against: the owner's, or, where
    nobody has verified it yet, the waiting sign-ups'."""
    owner = verified_owner(email)
    return [owner.user] if owner else unverified_only_accounts(email)
