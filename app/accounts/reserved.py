"""Who may take a username. One function, used by sign-up (password and
social) and by username change requests.

Names from Gemp or any other older system are NOT reserved (Ketura,
2026-11-22): anyone may register one, and someone who abuses that is banned.
Reserved are only the fixed words, and for a while the name an account just
changed away from."""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import ReservedName, User


def check_username_available(username, user=None):
    """Raise ValidationError unless `user` (None at sign-up) may have `username`."""
    name = username.lower()

    taken = User.objects.filter(username__iexact=username)
    if user is not None and user.pk:
        taken = taken.exclude(pk=user.pk)
    if taken.exists():
        raise ValidationError(_("That username is taken."), code="taken")

    if any(name.startswith(prefix) for prefix in settings.RESERVED_USERNAME_PREFIXES):
        raise ValidationError(_("That username is reserved."), code="reserved")

    reserved = ReservedName.objects.filter(name=name).first()
    if reserved is None:
        return
    if reserved.source == ReservedName.FIXED:
        raise ValidationError(_("That username is reserved."), code="reserved")
    if reserved.expires_at and reserved.expires_at <= timezone.now():
        return
    if user is not None and reserved.held_for_id == user.pk:
        return  # going back to their own previous name
    raise ValidationError(_("That username was in use recently and isn't available yet."), code="held")


def hold_previous_username(user, previous):
    """Keep `previous` for `user` for a while after their username changes, so that
    nobody can take it straight away to pass as them."""
    until = timezone.now() + settings.PREVIOUS_USERNAME_HELD_FOR
    ReservedName.objects.filter(source=ReservedName.HELD, held_for=user, name=user.username.lower()).delete()
    existing = ReservedName.objects.filter(name=previous.lower()).first()
    if existing is None:
        ReservedName.objects.create(name=previous.lower(), source=ReservedName.HELD, held_for=user, expires_at=until)
    elif existing.source == ReservedName.HELD:
        existing.held_for, existing.expires_at = user, until
        existing.save()
    # else: a fixed word (an admin gave them one and took it back); nothing to add
