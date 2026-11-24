"""When a social login's email belongs to an existing account (mellon-plan 01).

Someone signs in with Discord; Discord says the address is verified; that
address is already the verified address of an Argonauth account with no
Discord connected. They are never signed in on the strength of the email.
Instead the finished Discord login is held in their session for a few
minutes and they are asked to prove the account is theirs:

  - its password, or
  - a code emailed to the account's own address, or
  - signing in with a login already connected to it.

Whichever they choose is an ordinary sign-in of that account (two-step
sign-in included, if the account has it). When that sign-in completes in
the same browser while the held login is still fresh, the held login is
connected to the account: the same result as the Connected Logins page,
entered from the other end.
"""
import time

from django.contrib import messages
from django.dispatch import receiver
from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from allauth.account.signals import user_logged_in
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialAccount, SocialLogin

from .emails import verified_owner

SESSION_KEY = "pending_connect"
LIFETIME = 5 * 60


def get_pending(request):
    """The held login, if there is one and it is still fresh."""
    pending = request.session.get(SESSION_KEY)
    if not pending:
        return None
    if time.time() - pending["at"] > LIFETIME:
        discard(request)
        return None
    return pending


def discard(request):
    request.session.pop(SESSION_KEY, None)


def _existing_account_for(sociallogin):
    """The active account whose *verified* address the provider has *verified* too."""
    for address in sociallogin.email_addresses:
        if not address.verified or not address.email:
            continue
        match = verified_owner(address.email)
        if match and match.user.is_active:
            return match
    return None


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    # Removing a login on Connected Logins is refused when it is the only way in. allauth's
    # "Your account has no password set up." did not say that anything was refused, or why
    # (audit U-31). The page adds a "Set a Password" button under the first.
    error_messages = {
        **DefaultSocialAccountAdapter.error_messages,
        "no_password": gettext_lazy("You can't remove your only way to sign in. Set a password first, then remove this login."),
        "no_verified_email": gettext_lazy(
            "You can't remove this login until your account has a confirmed email address. Add one under Email Addresses first."
        ),
    }

    def get_app(self, request, provider, client_id=None):
        # A provider that is not set up (no client id in docker/.env) does not exist.
        # allauth routes its addresses all the same, and they answered with a server error.
        from allauth.socialaccount.models import SocialApp

        try:
            return super().get_app(request, provider, client_id=client_id)
        except SocialApp.DoesNotExist:
            raise Http404

    def pre_social_login(self, request, sociallogin):
        if request.user.is_authenticated or sociallogin.is_existing:
            return  # connecting from the Connected Logins page, or an ordinary sign-in
        match = _existing_account_for(sociallogin)
        if match is None:
            # No account, or the provider does not vouch for the address. Carry on to
            # the sign-up form, where a taken address is handled without revealing it.
            return
        # A new held login starts clean: a code sent for an earlier one is no use to it
        from . import codes

        codes.discard(request, "connect-existing")
        request.session[SESSION_KEY] = {
            "sociallogin": sociallogin.serialize(),
            "user": str(match.user_id),
            "email": match.email,
            "provider": sociallogin.account.get_provider().name,
            "at": time.time(),
        }
        raise ImmediateHttpResponse(redirect("connect_existing"))


@receiver(user_logged_in)
def connect_held_login(sender, request, user, **kwargs):
    pending = get_pending(request)
    if not pending:
        return
    discard(request)
    if pending["user"] != str(user.pk):
        return  # signed in as someone else: the held login is dropped, not connected
    sociallogin = SocialLogin.deserialize(pending["sociallogin"])
    account = sociallogin.account
    if SocialAccount.objects.filter(provider=account.provider, uid=account.uid).exists():
        return  # connected some other way in the meantime
    # Connects, fires allauth's signal and sends the "a login was connected" security email
    sociallogin.connect(request, user)
    messages.success(request, _("%(provider)s is now connected to your account.") % {"provider": pending["provider"]})
