import uuid

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from .validators import USERNAME_MAX_LENGTH, username_validators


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
    display_name = models.CharField(_("display name"), max_length=40)
    language = models.CharField(
        _("language"), max_length=10, choices=settings.LANGUAGES, default=settings.LANGUAGE_CODE
    )
    # When the username last changed, for the cooldown between changes
    username_changed_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Set by `erase_account`: personal data removed, kept only so that the ID
    # and its links cannot be claimed by someone else
    erased_at = models.DateTimeField(null=True, blank=True, editable=False)
    # No real names: the PC has no use for them
    first_name = None
    last_name = None

    REQUIRED_FIELDS = ["email", "display_name"]

    def get_full_name(self):
        return self.display_name

    def get_short_name(self):
        return self.display_name

    def __str__(self):
        return f"{self.display_name} ({self.username})"


class ReservedName(models.Model):
    """A username that is spoken for (mellon-plan 02, "Reserved Names").

    Three kinds, told apart by `source`:
      - a system ("gemp"): the name of an existing account there. Only the
        Argonauth account holding a link to that old account may take it.
      - "fixed": words nobody may take (admin, moderator, ...).
      - "held": a name someone recently changed away from, kept for them
        until `expires_at` so it cannot be grabbed to impersonate them.
    """

    FIXED, HELD = "fixed", "held"

    name = models.CharField(max_length=30, unique=True, help_text="Lower-cased")
    source = models.CharField(max_length=16)
    # The old account's ID in `source`, when source is a system
    external_id = models.CharField(max_length=64, blank=True)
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
    detail = models.CharField(max_length=255, blank=True)
    ip = models.CharField(max_length=45, blank=True)

    class Meta:
        ordering = ["-at", "-pk"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.kind} {self.detail}"
