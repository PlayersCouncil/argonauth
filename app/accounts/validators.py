import unicodedata

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.utils.translation import gettext_lazy as _

USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 30

# Gemp's character set; also survives being a MediaWiki and phpBB username.
username_charset = RegexValidator(
    rf"^[A-Za-z0-9_-]{{{USERNAME_MIN_LENGTH},{USERNAME_MAX_LENGTH}}}\Z",
    _("Usernames are 3 to 30 characters: letters, digits, underscore and hyphen."),
    code="invalid_username",
)

# The single list every path uses: the model field, allauth's sign-up
# (ACCOUNT_USERNAME_VALIDATORS) and the profile form.
username_validators = [username_charset]


def plain_text(value):
    """For names people are shown (and that apps are sent): no characters that cannot be
    seen or that rearrange what is around them. Line breaks and control codes, zero-width
    characters, and the direction overrides that make "Gandso" read as "osdnaG" (audit R-27)."""
    for character in value:
        if unicodedata.category(character) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            raise ValidationError(_("That contains a character that cannot be shown. Type it again without pasting."), code="invisible")


display_name_validators = [plain_text]


# Said under every box a username is typed into, before a mistake is made, not after
USERNAME_HINT = _("3 to 30 letters, digits, underscores or hyphens.")
