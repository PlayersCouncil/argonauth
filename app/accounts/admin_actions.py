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
from django.utils.translation import gettext_noop

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from . import emails, notices, recognised, signout
from .events import record
from .two_factor import tell
from .username_requests import rename

# For makemessages, which cannot see through tell()'s variable
_SUBJECTS = (
    gettext_noop("Your Email Address Was Replaced By An Admin"),
    gettext_noop("A Connected Login Was Removed From Your Account"),
    gettext_noop("Your Username Was Changed By An Admin"),
    gettext_noop("Password Sign-In Was Switched Off On Your Account"),
    gettext_noop("Your Old Username Can Now Be Taken By Anyone"),
)


def _lock(user):
    """Hold the account's row until the action is done, so that two admins (or a double
    click) cannot each act on what the other is changing."""
    get_user_model().objects.select_for_update().get(pk=user.pk)


def _line(by, what, reason, *, signed_out=False):
    """An account-log line for an admin action: who, why, then what. The reason comes
    before the details (addresses can be long), so that it is never the part a reader
    has to look for (audit Q-14)."""
    line = f"{by}. Reason: {reason}. {what}."
    return f"{line} Signed out everywhere." if signed_out else line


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
    Refused (ValidationError) if another account has verified `new`. The account is
    signed out everywhere in the same transaction: whoever has the lost mailbox may
    have used it to get in (Decision 9). Both the old primary address and the new one
    are told."""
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
        signout.everywhere(user, signout.EMAIL_REPLACED)
        notices.note(user, notices.ACCOUNT)  # the other sites keep a copy of the address
        record(user, "email_replaced_by_admin", _replaced_line(by, removed, new, reason))
    told = [old_primary] if old_primary and not emails.same(old_primary, new) else []
    tell(
        user,
        "Your Email Address Was Replaced By An Admin",
        "account/email/email_replaced_by_admin.txt",
        {"old": old_primary, "new": new},
        to=told + [new],
    )


def _replaced_line(by, removed, new, reason):
    """Replace Email Address's line: "<by>. Reason: <reason>. <old>, <old> -> <new>. Signed
    out everywhere." An account can have any number of addresses, and the line is cut at
    events.DETAIL_MAX: the removed addresses are listed while they fit, then counted, so that
    the new address and the end of the line are never what is cut (audit N4-K3-06)."""
    from .events import DETAIL_MAX

    def line(listed):
        rest = len(removed) - len(listed)
        old = ", ".join(listed) or "(none)"
        if rest:
            old = f"{old}, and {rest} more" if listed else f"{rest} addresses"
        return _line(by, f"{old} -> {new}", reason, signed_out=True)

    listed = list(removed)
    while listed and len(line(listed)) > DETAIL_MAX:
        listed.pop()
    return line(listed)


def can_lose(user, account):
    """Whether `user` still has a way to sign in once `account` is removed: a usable
    password, or another connected login."""
    return user.has_usable_password() or SocialAccount.objects.filter(user=user).exclude(pk=account.pk).exists()


def remove_connected_login(user, account, by, reason):
    """For a hijacked or unwanted provider login. Refused (ValidationError) if it is the
    account's last way to sign in: the admin sets a password first. Whoever signed in
    with the login is signed out with everyone else, in the same transaction, so that
    there is no removal that leaves them in (audit Q-03, Decision 9)."""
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
        account.delete()  # its provider tokens go with it
        signout.everywhere(user, signout.LOGIN_REMOVED)
        record(user, "login_removed_by_admin", _line(by, f"{name} ({uid})", reason, signed_out=True))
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
        # The rename closes any open request of theirs for another name: they are told (U4-16)
        from modqueue.models import Item

        from .username_requests import KIND

        closed = [
            item.data.get("requested", "")
            for item in Item.objects.filter(kind=KIND, subject=user, status=Item.OPEN).order_by("pk")
        ]
        previous = rename(user, new, by=by)
        record(user, "username_changed_by_admin", _line(by, f"{previous} -> {new}", reason))
    tell(
        user,
        "Your Username Was Changed By An Admin",
        "account/email/username_changed_by_admin.txt",
        {"previous": previous, "closed": [name for name in closed if name]},
    )


def password_form_used(user, by, request=None):
    """After the admin's password form changed `user`'s password: say which of its two
    things it did. Setting a password and switching password sign-in off are different
    acts and are recorded and worded as such (audit N-RC-03). Called inside the change's
    transaction (audit Q-15): the line, and forgetting the account's recognised browsers,
    stand or fall with the change. The mail is the last thing done, after the line is
    written, as for the other actions."""
    recognised.forget(user)
    notices.note(user, notices.PASSWORD)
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


def release_held_name(hold, by, reason):
    """Let anyone take an old username that is being held for the account that had it
    (ReservedName, source "held"). On that account's log, with the admin and the reason
    (audit Q-16), and the person is emailed. Returns False if the hold had already gone."""
    from .models import ReservedName

    with transaction.atomic():
        user = hold.held_for
        _lock(user)
        deleted, _ = ReservedName.objects.filter(pk=hold.pk, source=ReservedName.HELD, held_for=user).delete()
        if not deleted:
            return False
        record(user, "held_name_released_by_admin", _line(by, f"{hold.name} may now be taken by anyone", reason))
    # Whoever takes it next could pass as them to people who knew the old name: they are told
    tell(
        user,
        "Your Old Username Can Now Be Taken By Anyone",
        "account/email/held_name_released_by_admin.txt",
        {"name": hold.name},
    )
    return True


def delete_account(user, by=None, reason=""):
    """The admin's Delete, for an account with no links (the page refuses one with links,
    audit D-09). Removing someone's data on request is `erase_account`, which keeps a
    shell; this removes the account and everything of its own. Signed out everywhere
    first (sessions, app tokens, recognised browsers), and its mod-queue items go too,
    as on erasure. The account's ID is noted in the erasure list, so that a restore from
    a dump made before now names it among the accounts to remove again.

    What it leaves is what erasure leaves (W-21, audit K3): the admin's own history keeps
    the deletion itself (who, when, the reason, and the account's ID: accounts/admin.py,
    log_deletions), but its earlier entries about the account, which name it ("Frodo Baggins
    (frodo)") and quote admins' reasons, go; and the link log keeps its rows but not the
    reasons admins typed for this account (R-33).

    A staff account is never deleted (Decision 18): its staff mark is removed first, on its
    page. That keeps the last admin from deleting the site's last way into the admin, and an
    admin from deleting the record of what they did by deleting their own account. Who
    deleted an account and why (`by`, `reason`) goes into the erasure list as well as the
    admin's own history."""
    from links.models import Link
    from modqueue.models import Item

    from .erasure import _note_for_restores

    with transaction.atomic():
        _lock(user)
        if user.is_staff or user.is_superuser:
            raise ValidationError(_("This is a staff account: remove its staff status first."))
        if Link.objects.filter(user=user).exists():
            raise ValidationError(_("This account has links: unlink them first."))
        _note_for_restores(user, deleted_by=by, reason=reason)
        signout.everywhere(user, signout.DELETED)
        notices.note(user, notices.ERASED)  # to the other sites a deleted account is an erased one
        Item.objects.filter(subject=user).delete()
        _forget_in_the_histories(user)
        user.delete()


REASON_DELETED = "(reason removed when the account was deleted)"


def _forget_in_the_histories(user):
    """The names and reasons about `user` in the admin's history and the link log, taken out
    as erasure takes them (accounts/erasure.py), except the line of the deletion itself."""
    from django.contrib.admin.models import DELETION, LogEntry
    from django.contrib.contenttypes.models import ContentType

    from links.models import LinkEvent

    LinkEvent.objects.filter(user=user, action="admin").exclude(proof="").update(proof=REASON_DELETED)
    LogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(type(user)), object_id=str(user.pk)
    ).exclude(action_flag=DELETION).delete()
