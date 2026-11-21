"""Who may take a username. One function, used by sign-up (password and
social) and by the profile page."""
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
    if reserved.source == ReservedName.HELD:
        if reserved.expires_at and reserved.expires_at <= timezone.now():
            return
        if user is not None and reserved.held_for_id == user.pk:
            return  # going back to their own previous name
        raise ValidationError(_("That username was in use recently and isn't available yet."), code="held")

    # The name of an existing account in an older system
    from links.models import Link
    from links.systems import SYSTEMS

    if user is not None and user.pk and Link.objects.filter(
        user=user, system=reserved.source, external_id=reserved.external_id
    ).exists():
        return
    label = SYSTEMS[reserved.source].label if reserved.source in SYSTEMS else reserved.source
    raise ValidationError(
        _(
            "That is the name of an existing %(system)s account, so it is kept for its owner. "
            "If that's you, pick another username for now; once you've linked your %(system)s account "
            "you can change to this one."
        )
        % {"system": label},
        code="reserved_for_owner",
    )


def hold_previous_username(user, previous):
    """Keep `previous` for `user` for the cooldown period after they change away from it."""
    until = timezone.now() + settings.USERNAME_CHANGE_COOLDOWN
    ReservedName.objects.filter(source=ReservedName.HELD, held_for=user, name=user.username.lower()).delete()
    existing = ReservedName.objects.filter(name=previous.lower()).first()
    if existing is None:
        ReservedName.objects.create(name=previous.lower(), source=ReservedName.HELD, held_for=user, expires_at=until)
    elif existing.source == ReservedName.HELD:
        existing.held_for, existing.expires_at = user, until
        existing.save()
    # else: already reserved for another reason (their linked Gemp name); nothing to add


def next_username_change(user):
    """When `user` may next change username, or None if they may now."""
    if not user.username_changed_at:
        return None
    allowed = user.username_changed_at + settings.USERNAME_CHANGE_COOLDOWN
    return allowed if allowed > timezone.now() else None
