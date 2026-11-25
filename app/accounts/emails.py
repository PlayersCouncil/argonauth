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


# How many sign-ups may wait on one address that nobody has verified. Anyone can type any
# address into the sign-up form, with no access to its mailbox, so there can be more than
# one; an unlimited number was a pile to hash through and a fresh supply of emailed codes
# to guess at (re-check S-01, S-04).
WAITING_SIGN_UPS_PER_ADDRESS = 2


def unverified_only_accounts(email):
    """Accounts that typed `email`, have verified no address at all, and have no other way
    in: sign-ups still waiting for their first verification, oldest first. Whoever can
    read the mailbox may have such an account; nobody else can use it."""
    accounts = []
    for row in _rows(email, verified=False):
        user = row.user
        if EmailAddress.objects.filter(user=user, verified=True).exists():
            continue
        if SocialAccount.objects.filter(user=user).exists():
            continue
        accounts.append(user)
    return sorted(accounts, key=lambda user: (user.date_joined, user.pk))


def accounts_for_sign_in(email):
    """Whose password a sign-in by `email` is checked against: the owner's, or, where
    nobody has verified it yet, the newest waiting sign-up's. Never more than one: a
    wrong password costs one hash whatever is waiting."""
    owner = verified_owner(email)
    return [owner.user] if owner else unverified_only_accounts(email)[-1:]


def drop_older_waiting_sign_ups(email, keep=None):
    """Called when a new sign-up (`keep`) has just typed `email`: of the sign-ups waiting
    on it, only the newest WAITING_SIGN_UPS_PER_ADDRESS are kept, the new one among them.
    The others are deleted; they were never verified, so nobody could have used them.
    (The cost, accepted: two junk sign-ups with someone's address drop that person's own
    unfinished one, and they register again.) Returns how many went."""
    waiting = [
        user for user in unverified_only_accounts(email)
        # Only what an unfinished sign-up is: never signed in, not staff, nothing linked
        if user.last_login is None and not user.is_staff and not user.is_superuser and not user.links.exists()
        and (keep is None or user.pk != keep.pk)
    ]
    room = WAITING_SIGN_UPS_PER_ADDRESS - (1 if keep is not None else 0)
    dropped = waiting[:len(waiting) - room] if len(waiting) > room else []
    for user in dropped:
        user.delete()
    return len(dropped)
