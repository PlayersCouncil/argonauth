"""The "Send Again" button on the page that says "we have sent you an email"
(Ketura, 2026-11-23).

After registering, or signing in with an address not yet verified, a person
lands on that page. The button sends the verification email again, at most once
per settings.RESEND_SECONDS, and counts that time down while it waits.

A code as well as a link, for someone on their way into an app (Ketura, 2026-11-24).
The link breaks the journey: it opens in whatever the mail program likes, often another
browser or another device, and the app's sign-in cannot be finished there. So when the
person was sent here by an app, the email also carries a six-digit code, and the
waiting page has a box for it: typed there, it verifies the address, signs the person
in and carries straight on to the app, all in the browser that began. The link is
always in the email too, and works from anywhere, as before. Someone registering here
directly, heading to no app, gets the link alone: there is no journey to break.

The page looks and behaves the same for an address that already has an account
(registering with one shows the same page, so as not to give the account away):
the button is there, counts down, and says "sent"; what goes out is the "you
already have an account" email again.
"""
import time

from django.conf import settings
from django.core.cache import cache
from django.dispatch import receiver
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from allauth.account import signals
from allauth.account.adapter import get_adapter
from allauth.account.internal.flows import email_verification
from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.account.utils import get_next_redirect_url

from argonauth.ratelimit import allow, blocked

from . import codes, emails

SESSION_KEY = "argonauth_verifying"
CODE = "verify-email"
CODE_LIFETIME = 15 * 60
# Wrong codes for one ADDRESS in a day, across every code sent and every sign-up that
# typed it: a verified address is what makes an address someone's, so guessing at it is
# bounded outright. (Counted per account, each new sign-up with the same address brought
# a fresh allowance: re-check S-04.)
WRONG_CODES_A_DAY = 20
WRONG_CODES = "verify-code-wrong"


def codes_spent(email):
    """Has this address had its day's wrong codes? Then no code is sent or accepted for
    it until tomorrow; the link in the email still works."""
    return blocked(WRONG_CODES, email.lower(), WRONG_CODES_A_DAY, 24 * 60 * 60)


def app_ahead(request):
    """The name of the app this browser is on its way into, or "": from the request
    itself (the sign-up or sign-in form carries `next`), or from what the waiting page
    remembered of it."""
    from oidc.views import app_for

    state = request.session.get(SESSION_KEY) or {}
    return app_for(get_next_redirect_url(request) or state.get("next"))


def _bound(user_pk, email):
    return f"{user_pk}:{email.lower()}"


def code_for_email(request, address):
    """Called as a verification email is written. Returns the code to put in it, having
    started it in this browser's session, or "" when no code belongs in this one."""
    if request is None or not hasattr(request, "session") or not app_ahead(request):
        return ""
    if codes_spent(address.email):
        codes.discard(request, CODE)
        return ""
    return codes.issue(request, CODE, _bound(address.user_id, address.email), lifetime=CODE_LIFETIME)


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
    if app_ahead(request) and user is None and not codes_spent(email):
        # An address that already has an account, or a form the honeypot caught: no code
        # was sent, and the page must not show that. A code nobody was told stands in,
        # so that the box, the wrong answers and the running out of tries are all the same.
        codes.issue(request, CODE, _bound("nobody", email), lifetime=CODE_LIFETIME)
    # No record of a send means one has just gone (or is treated as if it had)
    _stamp(email, only_if_missing=True)


def waiting(request):
    """Who this browser is waiting on, with the seconds left before another send, or None."""
    state = request.session.get(SESSION_KEY)
    if not state:
        return None
    left = seconds_before_another(state["email"])
    bound = _bound(state["user"] or "nobody", state["email"])
    spent = codes_spent(state["email"])
    return {
        **state, "seconds_left": left, "app": app_ahead(request),
        "code": not spent and codes.pending(request, CODE, bound),
        # Said on the page in place of the box, so that Send Again is not pressed for a code that will not come
        "codes_spent": spent and bool(app_ahead(request)),
    }


def enter_code(request, typed):
    """The code box on the waiting page. Returns (response, error): the response to send
    when the code was right (the person is signed in and on their way), or None and the
    sentence to show."""
    state = request.session.get(SESSION_KEY)
    wrong = _("That isn't the code from the email. Check it and try again.")
    spent = _("That code can no longer be used. Press Send Again for a new one.")
    too_many = _("Too many wrong codes today. Use the link in the email instead.")
    if not state:
        return None, spent
    if codes_spent(state["email"]):
        codes.discard(request, CODE)
        return None, too_many
    bound = _bound(state["user"] or "nobody", state["email"])
    if not codes.pending(request, CODE, bound):
        return None, spent
    address = None
    if state["user"]:
        address = EmailAddress.objects.filter(user_id=state["user"], email=state["email"].lower(), verified=False).first()
    if not codes.check(request, CODE, typed, bound) or address is None:
        if not allow(WRONG_CODES, state["email"].lower(), WRONG_CODES_A_DAY, 24 * 60 * 60) or codes_spent(state["email"]):
            codes.discard(request, CODE)
            return None, too_many
        return None, (wrong if codes.pending(request, CODE, bound) else spent)
    # Exactly what pressing Confirm on the emailed link does in this browser: verify, sign
    # in (it is the browser that registered), and go where the person was going
    onward = state.get("next") or ""
    verified, response = email_verification.verify_email_and_resume(request, EmailConfirmationHMAC.create(address))
    if not verified:
        return None, spent  # verified by another account in the meantime: allauth has said so
    request.session.pop(SESSION_KEY, None)
    return response or redirect(onward or "account_login"), None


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


def seconds_before_another(email):
    """How long until another verification email may go to `email`; 0 for now."""
    sent_at = cache.get(_stamp_key(email))
    return 0 if sent_at is None else max(0, int(settings.RESEND_SECONDS - (time.time() - sent_at) + 0.999))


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
