"""What an admin can do to an account from its page in the admin, beyond saving the form.

Ketura's rule (2026-11-24): whatever an admin does to an account is recorded on that
account. Each action here takes a reason, writes one line to the account log naming the
admin and the reason, and emails the person. Remove Two-Factor (two_factor.py) is the
first of them and the model for the rest. The admin pages that call these are in
admin.py; `by` is who did it, as text ("admin:root").
"""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as _noop

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from . import emails
from .events import record
from .two_factor import tell
from .username_requests import rename

# For makemessages, which cannot see through tell()'s variable
_SUBJECTS = (
    _noop("Your Email Address Was Replaced By An Admin"),
    _noop("A Connected Login Was Removed From Your Account"),
    _noop("Your Username Was Changed By An Admin"),
    _noop("Password Sign-In Was Switched Off On Your Account"),
)


def _lock(user):
    """Hold the account's row until the action is done, so that two admins (or a double
    click) cannot each act on what the other is changing."""
    get_user_model().objects.select_for_update().get(pk=user.pk)


def _line(by, what, reason):
    return f"{by}: {what}. Reason: {reason}"


def provider_name(account):
    """"Discord", or the provider's key if it is no longer set up here."""
    try:
        return account.get_provider().name
    except Exception:  # noqa: BLE001  (a provider whose app was removed from the settings)
        return account.provider.title()


def _taken(owner):
    return ValidationError(
        _("That address is verified on another account (%(name)s). An address belongs to the account that verified it.")
        % {"name": owner.user.username if owner else _("another account")}
    )


def replace_email(user, new, by, reason):
    """For someone whose mailbox is gone: `new` becomes the account's one address,
    verified on the admin's word, and every other address of the account is removed.
    Refused (ValidationError) if another account has verified `new`. Both the old
    primary address and the new one are told."""
    new = new.strip().lower()
    with transaction.atomic():
        _lock(user)
        owner = emails.verified_owner(new)
        if owner is not None and owner.user_id != user.pk:
            raise _taken(owner)
        rows = list(EmailAddress.objects.filter(user=user))
        old_primary = next((row.email for row in rows if row.primary), user.email)
        if any(emails.same(row.email, new) and row.verified and row.primary for row in rows) and len(rows) == 1:
            raise ValidationError(_("That is already their only address, and it is verified."))
        removed = [row.email for row in rows if not emails.same(row.email, new)]
        EmailAddress.objects.filter(pk__in=[row.pk for row in rows if not emails.same(row.email, new)]).delete()
        try:
            with transaction.atomic():
                EmailAddress.objects.update_or_create(
                    user=user, email=new, defaults={"verified": True, "primary": True}
                )
        except IntegrityError:
            # Verified on another account between the check and the write
            raise _taken(emails.verified_owner(new)) from None
        user.email = new
        user.save(update_fields=["email"])
        record(user, "email_replaced_by_admin", _line(by, f"{', '.join(removed) or '(none)'} -> {new}", reason))
    told = [old_primary] if old_primary and not emails.same(old_primary, new) else []
    tell(
        user,
        "Your Email Address Was Replaced By An Admin",
        "account/email/email_replaced_by_admin.txt",
        {"old": old_primary, "new": new},
        to=told + [new],
    )


def can_lose(user, account):
    """Whether `user` still has a way to sign in once `account` is removed: a usable
    password, or another connected login."""
    return user.has_usable_password() or SocialAccount.objects.filter(user=user).exclude(pk=account.pk).exists()


def remove_connected_login(user, account, by, reason):
    """For a hijacked or unwanted provider login. Refused (ValidationError) if it is the
    account's last way to sign in: the admin sets a password first."""
    with transaction.atomic():
        _lock(user)
        account = SocialAccount.objects.filter(pk=account.pk, user=user).first()
        if account is None:
            raise ValidationError(_("That login is no longer connected to this account."))
        user.refresh_from_db(fields=["password"])
        if not can_lose(user, account):
            raise ValidationError(
                _("This is their only way to sign in: they have no password and no other connected login. "
                  "Give them a password first (Set password, under Password on their page), then remove it.")
            )
        name, uid = provider_name(account), account.uid
        account.delete()  # its tokens go with it
        record(user, "login_removed_by_admin", _line(by, f"{name} ({uid})", reason))
    tell(
        user,
        "A Connected Login Was Removed From Your Account",
        "account/email/login_removed_by_admin.txt",
        {"provider": name},
    )


def change_username(user, new, by, reason):
    """Rename someone, with the same hold on the old name as an approved request.
    ValidationError if `new` is not free."""
    with transaction.atomic():
        _lock(user)
        user.refresh_from_db()
        if new == user.username:
            raise ValidationError(_("That is their username already."))
        previous = rename(user, new)
        record(user, "username_changed_by_admin", _line(by, f"{previous} -> {new}", reason))
    tell(
        user,
        "Your Username Was Changed By An Admin",
        "account/email/username_changed_by_admin.txt",
        {"previous": previous},
    )


def password_form_used(user, by, request=None):
    """After the admin's password form changed `user`'s password: say which of its two
    things it did. Setting a password and switching password sign-in off are different
    acts and are recorded and worded as such (audit N-RC-03)."""
    from . import recognised

    recognised.forget(user)  # either way, no browser stays recognised for the account (Decision 8)
    if user.has_usable_password():
        record(user, "password_set_by_admin", by, request=request)
        tell(user, "Your Password Was Changed By An Admin", "account/email/password_set_by_admin.txt")
    else:
        record(user, "password_disabled_by_admin", by, request=request)
        tell(
            user,
            "Password Sign-In Was Switched Off On Your Account",
            "account/email/password_disabled_by_admin.txt",
            {"has_login": SocialAccount.objects.filter(user=user).exists()},
        )
