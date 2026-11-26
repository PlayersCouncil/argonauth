import uuid

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .validators import USERNAME_MAX_LENGTH, display_name_validators, tidy_spaces, username_validators


def language_choices():
    """A function, so that the list is read when needed and stays out of the migrations:
    a dev machine has one language more than production (settings.DEVLANG)."""
    return settings.LANGUAGES


class User(AbstractUser):
    """An Argonauth account.

    The id is a random UUID and is what every app keys on (the token's
    `sub`): it never changes, while username, display name and email can.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(
        _("username"),
        max_length=USERNAME_MAX_LENGTH,
        unique=True,
        validators=username_validators,
        error_messages={"unique": _("That username is taken.")},
    )
    display_name = models.CharField(_("Display Name"), max_length=40, validators=display_name_validators)
    language = models.CharField(
        _("language"), max_length=10, choices=language_choices, default=settings.LANGUAGE_CODE
    )
    # When the username last changed (an admin approving a request)
    username_changed_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Set by `erase_account`: personal data removed, kept only so that the ID
    # and its links cannot be claimed by someone else
    erased_at = models.DateTimeField(null=True, blank=True, editable=False)
    # No real names: the PC has no use for them
    first_name = None
    last_name = None

    REQUIRED_FIELDS = ["email", "display_name"]

    def save(self, *args, **kwargs):
        # However the name arrived (a command, the seed, a script), its spacing is put right
        self.display_name = tidy_spaces(self.display_name)
        # One transaction for the change and what is written down about it as it is saved
        # (accounts/events.py: the account log's line, and the notice to the other sites,
        # which is sent only once this has committed and so never says the old name)
        # A new password set by any route allauth does not see (Django's own `manage.py
        # changepassword`, a script): no browser stays recognised across it (Decision 8).
        # set_password marks it; a hasher upgrade at sign-in saves without the mark.
        new_password = self._password is not None and not self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if new_password:
                from . import recognised

                recognised.forget(self)

    def get_full_name(self):
        return self.display_name

    def get_short_name(self):
        return self.display_name

    def __str__(self):
        return f"{self.display_name} ({self.username})"


class ReservedName(models.Model):
    """A username that is spoken for.

    Two kinds, told apart by `source`:
      - "fixed": words nobody may take (admin, moderator, ...).
      - "held": a name an account recently changed away from, kept for it
        until `expires_at` so it cannot be grabbed to impersonate them.

    The names of accounts in Gemp and the other older systems are not reserved
    (Ketura, 2026-11-22).
    """

    FIXED, HELD = "fixed", "held"

    name = models.CharField(max_length=30, unique=True, help_text="Lower-cased")
    source = models.CharField(max_length=16)
    held_for = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.CASCADE, related_name="held_names"
    )
    expires_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} ({self.source})"


class AccountEvent(models.Model):
    """What happened to an account and when: sign-ins and changes. Never edited.

    This is the record the privacy page describes. It exists so that an admin
    can answer "was that me?" and untangle a disputed or stolen account.
    Erasing an account deletes its events.
    """

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    kind = models.CharField(max_length=40)
    # Unbounded: an admin's line holds addresses and a reason, and a cut line could lose
    # the reason (audit Q-14). events.record keeps it to a sane length.
    detail = models.TextField(blank=True)
    ip = models.CharField(max_length=45, blank=True)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.kind} {self.detail}"


class RateCount(models.Model):
    """One counter of argonauth/ratelimit.py: how often something happened since the
    first time in the current period. A table of its own, not the cache, so that a
    counter is added to in one statement (two requests at once cannot both read 2 and
    both write 3) and lasts exactly as long as its period (audit R-11)."""

    name = models.CharField(max_length=64, unique=True)  # a digest of what is being counted
    count = models.PositiveIntegerField(default=1)
    expires = models.DateTimeField(db_index=True)
    # Until when nothing more may be counted here (ratelimit.claim): the wait after a wrong
    # password, kept in the same row as its count so that both change in one statement
    held_until = models.DateTimeField(null=True, blank=True)


class AppNotice(models.Model):
    """Something one of the Council's other sites is to be told about an account, and how
    the telling has gone (accounts/notices.py). Written with the change itself; finished
    rows are pruned by housekeeping."""

    app = models.CharField(max_length=20)
    sub = models.CharField(max_length=36)  # the account's ID; not a key to it, since the account may be deleted
    kind = models.CharField(max_length=20)
    made = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_try = models.DateTimeField(default=timezone.now)
    done = models.DateTimeField(null=True, blank=True)
    outcome = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [models.Index(fields=["done", "next_try"], name="notice_due"), models.Index(fields=["app", "sub"], name="notice_account")]

    def __str__(self):
        return f"{self.app}: {self.kind} {self.sub}"


class RecognisedBrowser(models.Model):
    """A browser that has completed a sign-in to the account (Ketura's Decision 8 on the
    third audit pass; accounts/recognised.py). Only a digest of the browser's token is
    kept. It changes which wait a password check from that browser meets, and nothing else.
    Listed on the Sessions page, where it can be forgotten (Decision 13)."""

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="recognised_browsers")
    digest = models.CharField(max_length=64, unique=True)
    made = models.DateTimeField()  # first recognised
    last_used = models.DateTimeField(db_index=True)  # the last sign-in completed in it
    # What the browser called itself when it was first recognised, for the Sessions page to
    # tell one from another ("Firefox on Windows"). Empty for those recognised before it was kept.
    user_agent = models.CharField(max_length=200, blank=True, default="")
    # A digest of the one name (username or address, tidied as accounts/throttle.py tidies it)
    # its last sign-in was typed with: the only name it is recognised at, so that the cookie
    # tells nobody which other names are the account's (fourth pass W-08). Empty: none.
    name_digest = models.CharField(max_length=64, blank=True, default="")


class KnownToSite(models.Model):
    """That one of the Council's other sites knows this account (Ketura's Decision 11 on the
    fourth audit pass, and its amendment): a sign-in to one of that site's clients has
    completed (its code redeemed at the token endpoint), or a link was made for the account
    in the system one of that site's clients speaks for (an admin's, the Link API's, a
    command's). A site is told about an account only once this exists (accounts/notices.py,
    `sites_to_tell`), and from then on for good. It cannot be worked out from tokens, which
    expire. A site with several clients (a dev and a live one) is one site: `site` is the
    client's (links.ClientProfile.site)."""

    SIGN_IN, LINK = "sign-in", "link"

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="known_to_sites")
    site = models.CharField(max_length=20)
    first = models.DateTimeField(default=timezone.now)
    how = models.CharField(max_length=10)  # how the site first came to know it: SIGN_IN or LINK
    last_sign_in = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "site"], name="one_record_per_account_and_site")]

    def __str__(self):
        return f"{self.site}: {self.user_id} ({self.how})"
