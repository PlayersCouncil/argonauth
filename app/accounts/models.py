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
