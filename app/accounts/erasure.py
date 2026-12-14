from django.db import transaction
from django.utils import timezone

from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.socialaccount.models import SocialAccount
from allauth.usersessions.models import UserSession

from .models import AccountEvent, ReservedName

REASON_ERASED = "(reason removed when the account was erased)"


def _note_for_restores(user, deleted_by=None, reason=""):
    """One line in settings.ERASURE_LIST_FILE: when, and which account ID. A restore brings
    an erased account back, and deploy/restore.sh lists from this file the erasures to make
    again (audit S-15). Written when the erasure's transaction commits, so that an erasure
    rolled back is not listed as made. Whether the file can be written is checked before,
    inside the transaction: if it cannot, nothing is erased, and the error says why. Skipped
    only where the folder does not exist (a test run, a dev machine without the containers).

    A deletion's line also says which admin made it and why (Decision 18). The admin's own
    history says so too, but that history goes with the admin's account, should it ever be
    deleted in its turn: this file does not."""
    import logging
    import os

    from django.conf import settings

    log = logging.getLogger(__name__)
    path = settings.ERASURE_LIST_FILE
    if not path.parent.is_dir():
        log.warning("erasure of %s not noted: %s does not exist", user.pk, path.parent)
        return
    if not os.access(path if path.exists() else path.parent, os.W_OK):
        raise PermissionError(f"cannot write {path}, where erasures are noted for restores; nothing was erased")
    line = f"{timezone.now():%Y-%m-%dT%H:%M:%SZ} {user.pk}"
    if deleted_by is not None:
        said = " ".join("".join(c if c.isprintable() else " " for c in reason).split())
        line += f" deleted by {deleted_by.pk} ({deleted_by.username}): {said}"
    line += "\n"

    def write():
        try:
            with open(path, "a", encoding="utf-8") as file:
                file.write(line)
        except OSError as error:
            # Erased, but not noted: an admin must add the line by hand (it is in this message)
            log.error("erasure of %s made but not noted in %s (%s); add this line to it: %s", user.pk, path, error, line.strip())

    transaction.on_commit(write)


@transaction.atomic
def erase(user):
    """Remove everything personal from an account and leave a disabled shell.

    Kept: the permanent ID and the account's links, so that nobody else can
    later claim the old accounts it had proven were its own, and so apps can
    recognise the ID as belonging to nobody any more.
    """
    from django.contrib.sessions.models import Session

    _note_for_restores(user)
    from . import notices

    notices.note(user, notices.ERASED)
    # Which Council sites the person used, and when they last signed in to each: nothing reads
    # it once the sites have been noted as to be told (fifth pass N5-L6-03). The notices
    # themselves hold only the site and the account's ID.
    from .models import KnownToSite

    KnownToSite.objects.filter(user=user).delete()
    for session in UserSession.objects.filter(user=user):
        Session.objects.filter(session_key=session.session_key).delete()
    UserSession.objects.filter(user=user).delete()
    EmailAddress.objects.filter(user=user).delete()
    SocialAccount.objects.filter(user=user).delete()
    Authenticator.objects.filter(user=user).delete()
    ReservedName.objects.filter(held_for=user).delete()
    # Their requests in the mod queue name them and quote them
    from modqueue.models import Item

    Item.objects.filter(subject=user).delete()
    from allauth.idp.oidc.models import Token

    Token.objects.filter(user=user).delete()
    from . import recognised

    recognised.forget(user)
    # The link log keeps every attempt for good, but an admin's typed reason for linking or
    # unlinking this account often names the person's email address (audit R-33). The rows
    # stay, so the link history is whole; only the reason goes.
    from links.models import LinkEvent

    LinkEvent.objects.filter(user=user, action="admin").exclude(proof="").update(proof=REASON_ERASED)

    user.username = f"erased-{user.pk.hex[:20]}"
    user.display_name = "(erased)"
    user.email = ""
    user.set_unusable_password()
    user.is_active = user.is_staff = user.is_superuser = False
    user.erased_at = timezone.now()
    user.save()
    user.groups.clear()
    user.user_permissions.clear()
    # Last, so that the changes just made are not left behind as a trail of the old names
    AccountEvent.objects.filter(user=user).delete()
    # The admin's own history names the account ("Frodo Baggins (frodo)") and quotes the
    # reasons admins gave, which often name an email address (audit R-33)
    from django.contrib.admin.models import LogEntry
    from django.contrib.contenttypes.models import ContentType

    LogEntry.objects.filter(content_type=ContentType.objects.get_for_model(type(user)), object_id=str(user.pk)).delete()
