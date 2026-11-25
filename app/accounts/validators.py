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


# Characters that are letters, marks or symbols to Unicode but show as nothing: the Hangul
# fillers, the Braille blank and the musical null notehead (symbols with no ink), the
# combining grapheme joiner, the Khmer inherent vowels, Mongolian and other variation
# selectors (audit R-27). Each passes as part of a "name" that looks empty.
BLANK = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, 0x1D159]
    + list(range(0x180B, 0x1810))
    + list(range(0xFE00, 0xFE10))
    + list(range(0xE0100, 0xE01F0))
)
# Marks one letter may carry. Every written language needs few (Vietnamese two, Thai a vowel
# and a tone mark); dozens stacked on one letter spill over the lines around the name.
MOST_MARKS_PER_LETTER = 3
CANNOT_BE_SHOWN = _("That contains a character that cannot be shown. Type it again without pasting.")
ONE_SPACE = _("Put one ordinary space between words.")


def plain_text(value):
    """For names people are shown (and that apps are sent): no characters that cannot be
    seen or that rearrange what is around them. Line breaks and control codes, zero-width
    characters, the direction overrides that make "Gandso" read as "osdnaG", characters
    that render blank, and piles of accents on one letter (audit R-27). And at least one
    character that can be seen. Words are parted by one ordinary space: no runs of spaces and
    no other kind of space (no-break, em, ideographic), which stretch a name out of shape.
    (A person typing a name never meets that last rule: `tidy_spaces` below has already
    put the spacing right for them.)"""
    marks = 0
    visible = False
    if "  " in value:
        raise ValidationError(ONE_SPACE, code="spaces")
    for character in value:
        category = unicodedata.category(character)
        if category in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") or ord(character) in BLANK:
            raise ValidationError(CANNOT_BE_SHOWN, code="invisible")
        if category == "Zs" and character != " ":
            raise ValidationError(ONE_SPACE, code="spaces")
        if category in ("Mn", "Me"):
            marks += 1
            if marks > MOST_MARKS_PER_LETTER:
                raise ValidationError(CANNOT_BE_SHOWN, code="invisible")
        else:
            marks = 0
            visible = visible or category[0] in "LNPS"
    if value and not visible:
        raise ValidationError(CANNOT_BE_SHOWN, code="invisible")


display_name_validators = [plain_text]


def tidy_spaces(value):
    """A name as typed, with its spacing put right: every kind of space (no-break, em, the
    ideographic space a Japanese keyboard types) becomes an ordinary one, runs of them
    become one, and none is left at either end. Done for the person wherever a display
    name is typed (accounts/forms.py, DisplayNameField) and whenever one is saved, so that
    `plain_text` above only ever refuses odd spacing that arrived some other way."""
    spaced = "".join(" " if unicodedata.category(character) == "Zs" else character for character in str(value))
    return " ".join(part for part in spaced.split(" ") if part)


# Said under every box a username is typed into, before a mistake is made, not after
USERNAME_HINT = _("3 to 30 letters, digits, underscores or hyphens.")
