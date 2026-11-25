from django.db import transaction
from django.utils import timezone

from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.socialaccount.models import SocialAccount
from allauth.usersessions.models import UserSession

from .models import AccountEvent, ReservedName

REASON_ERASED = "(reason removed when the account was erased)"


@transaction.atomic
def erase(user):
    """Remove everything personal from an account and leave a disabled shell.

    Kept: the permanent ID and the account's links, so that nobody else can
    later claim the old accounts it had proven were its own, and so apps can
    recognise the ID as belonging to nobody any more.
    """
    from django.contrib.sessions.models import Session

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
