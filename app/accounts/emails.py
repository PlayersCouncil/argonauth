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


def unverified_only_accounts(email, with_provider_logins=False):
    """Accounts that typed `email`, have verified no address at all, and have no other way
    in: sign-ups still waiting for their first verification, oldest first. Whoever can
    read the mailbox may have such an account; nobody else can use it.

    `with_provider_logins`: also those made with a provider login (Discord, Google) that
    gave the address unverified, or none and it was typed. They have another way in, so a
    password sign-in or reset never reaches them; but they are waiting sign-ups all the same,
    and count as such when older ones are dropped (W-20)."""
    accounts = []
    for row in _rows(email, verified=False):
        user = row.user
        if EmailAddress.objects.filter(user=user, verified=True).exists():
            continue
        if not with_provider_logins and SocialAccount.objects.filter(user=user).exists():
            continue
        accounts.append(user)
    return sorted(accounts, key=lambda user: (user.date_joined, user.pk))


def accounts_for_sign_in(email):
    """Whose password a sign-in by `email` is checked against: the owner's, or, where
    nobody has verified it yet, the newest waiting sign-up's. Never more than one: a
    wrong password costs one hash whatever is waiting."""
    owner = verified_owner(email)
    return [owner.user] if owner else unverified_only_accounts(email)[-1:]


# Marks a confirmation link whose sign-up was dropped, so that opening it says so (Q-08)
REPLACED = "sign-up-replaced"


def was_replaced(address_pk):
    """Was the address row `address_pk` (now gone) a sign-up dropped for a newer one?"""
    from argonauth import ratelimit

    return ratelimit.seconds_left(REPLACED, f"address:{address_pk}") > 0


def drop_older_waiting_sign_ups(email, keep=None):
    """Called when a new sign-up (`keep`) has just typed `email`: of the sign-ups waiting
    on it, only the newest WAITING_SIGN_UPS_PER_ADDRESS are kept, the new one among them.
    The others are deleted; they were never verified, so nobody could have used them.
    (The cost, accepted: two junk sign-ups with someone's address drop that person's own
    unfinished one, and they register again.) Returns how many went.

    Sign-ups made with a provider login count, and are dropped, like any other: for an
    address with an owner every sign-up, of either kind, counts toward "replaced"
    (verification.TAKEN_SIGN_UPS), so here too, or "replaced" would show which addresses
    have an owner (W-20).

    Sign-ups that arrive together each run this. The address's rows are locked first, so
    the runs mostly take turns. The lock covers only rows already committed, so a sign-up
    whose own row commits after the newer ones have run can survive: ten at once have left
    three (fourth pass, Info). That is harmless: sign-in by the address checks only the
    newest. Only sign-ups older than `keep` are ever dropped; `keep` itself never is, here
    (its own request is still using it); a later run drops it if two newer ones have arrived
    meanwhile."""
    from django.db import transaction

    from argonauth import ratelimit
    from allauth.account.models import EmailAddress

    with transaction.atomic():
        list(EmailAddress.objects.select_for_update().filter(email=email.lower()).values_list("pk", flat=True))
        waiting = [
            user for user in unverified_only_accounts(email, with_provider_logins=True)
            # Only what an unfinished sign-up is: never signed in, not staff, nothing linked
            if user.last_login is None and not user.is_staff and not user.is_superuser and not user.links.exists()
            and (keep is None or user.pk != keep.pk)
        ]
        room = WAITING_SIGN_UPS_PER_ADDRESS - (1 if keep is not None else 0)
        dropped = waiting[:len(waiting) - room] if len(waiting) > room else []
        if keep is not None:
            # Never one newer than `keep`: that one's own run decides about `keep`
            dropped = [user for user in dropped if (user.date_joined, user.pk) < (keep.date_joined, keep.pk)]
        lifetime = _link_lifetime()
        for user in dropped:
            for pk in EmailAddress.objects.filter(user=user).values_list("pk", flat=True):
                ratelimit.hold(REPLACED, f"address:{pk}", lifetime)
            user.delete()
    return len(dropped)


def _link_lifetime():
    from allauth.account import app_settings

    return 60 * 60 * 24 * app_settings.EMAIL_CONFIRMATION_EXPIRE_DAYS
