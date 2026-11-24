"""The "Send Again" button on the page that says "we have sent you an email"
(Ketura, 2026-11-23).

After registering, or signing in with an address not yet verified, a person
lands on that page. The button sends the verification email again, at most once
per settings.RESEND_SECONDS, and counts that time down while it waits.

The page looks and behaves the same for an address that already has an account
(registering with one shows the same page, so as not to give the account away):
the button is there, counts down, and says "sent"; what goes out is the "you
already have an account" email again.
"""
import time

from django.conf import settings
from django.core.cache import cache
from django.dispatch import receiver
from django.urls import reverse
from django.utils.http import urlencode

from allauth.account import signals
from allauth.account.adapter import get_adapter
from allauth.account.internal.flows import email_verification
from allauth.account.models import EmailAddress
from allauth.account.utils import get_next_redirect_url

from . import emails

SESSION_KEY = "argonauth_verifying"


def _stamp_key(email):
    return f"verification-sent:{email.lower()}"


def _stamp(email, only_if_missing=False):
    if only_if_missing:
        cache.add(_stamp_key(email), time.time(), settings.RESEND_SECONDS)
    else:
        cache.set(_stamp_key(email), time.time(), settings.RESEND_SECONDS)


@receiver(signals.email_confirmation_sent)
def _sent(sender, request, confirmation, **kwargs):
    _stamp(confirmation.email_address.email)


def waiting_on(request, user):
    """Called as the browser is sent to the "verify your email" page."""
    if user is not None:
        address = EmailAddress.objects.filter(user=user, verified=False).order_by("-primary").first()
        email = address.email if address else ""
    else:
        # Registering with an address that has an account: the page must look the same
        email = (request.POST.get("email") or "").strip()
    if not email:
        request.session.pop(SESSION_KEY, None)
        return
    request.session[SESSION_KEY] = {
        "user": str(user.pk) if user is not None else None,
        "email": email,
        # Where they were heading (an app's sign-in request, say), for sign_in_url below
        "next": get_next_redirect_url(request) or "",
    }
    # No record of a send means one has just gone (or is treated as if it had)
    _stamp(email, only_if_missing=True)


def waiting(request):
    """Who this browser is waiting on, with the seconds left before another send, or None."""
    state = request.session.get(SESSION_KEY)
    if not state:
        return None
    sent_at = cache.get(_stamp_key(state["email"]))
    left = 0 if sent_at is None else max(0, int(settings.RESEND_SECONDS - (time.time() - sent_at) + 0.999))
    return {**state, "seconds_left": left}


def verified_elsewhere(request):
    """True if the address this browser is waiting on has since been verified, which then
    happened somewhere else (the link opened on a phone, say): in this browser, pressing
    Confirm signs the person in and they never see the waiting page again. The waiting
    is over either way, so it is forgotten; `sign_in_url` says where to send them."""
    state = request.session.get(SESSION_KEY)
    if not state or not state["user"]:
        return False
    if not EmailAddress.objects.filter(user_id=state["user"], email=state["email"].lower(), verified=True).exists():
        return False
    return True


def sign_in_url(request):
    """The sign-in page, carrying on afterwards to wherever this browser was heading."""
    state = request.session.get(SESSION_KEY) or {}
    url = reverse("account_login")
    return f"{url}?{urlencode({'next': state['next']})}" if state.get("next") else url


def send_again(request):
    """Returns the address it was (or appears to have been) sent to, or None if there is nothing to send."""
    state = waiting(request)
    if not state:
        return None
    email = state["email"]
    if state["seconds_left"] > 0:
        return email  # pressed early (two tabs, a script): nothing more is sent
    if state["user"]:
        address = EmailAddress.objects.filter(user_id=state["user"], email__iexact=email, verified=False).first()
        if address is not None:
            email_verification.send_verification_email_to_address(request, address)
    elif emails.verified_owner(email) and email_verification.handle_verification_email_rate_limit(request, email):
        # Only where there is such an account. This branch is also reached after a form
        # caught by the honeypot, with an address nobody has: then nothing is sent at all.
        get_adapter().send_account_already_exists_mail(email)
    _stamp(email)
    return email
