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
