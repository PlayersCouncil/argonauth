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
always in the email too; opened in any other browser it asks for the account's password
first (accounts/views.py, ConfirmEmail). Someone registering here directly, heading to
no app, gets the link alone: there is no journey to break.

The page looks and behaves the same for an address that already has an account
(registering with one shows the same page, so as not to give the account away): the
button is there, counts down, and says "sent"; what goes out is the "you already have
an account" email again, with a code nobody is told standing in for the real one when
the sign-up was on the way into an app (re-check Q-05). Every answer on this page is
worked out the same way for both: from whether a mail was allowed to go (allauth's one a
minute per address, the day's allowance per network in adapter.send_mail), never from
whether the address has an owner.

What a waiting browser can be waiting on (`kind` in its session state):
  "account": a sign-up (or a sign-in) whose account exists and has not verified its address;
  "taken":   a sign-up for an address someone has verified: no account was made;
  "decoy":   a form the site treated as a bot's (the hidden honeypot field): nothing was
             made and nothing sent, though the page says otherwise.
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

from argonauth import ratelimit
from argonauth.ratelimit import address_key, allow, blocked, client_ip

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
# ...except at a decoy's box (no account, no mail, a code nobody was sent): a guess there
# can never be right, and counted against the address it let a stranger spend a named
# person's codes for the day without making anything (re-check Q-11). Counted against the
# network it came from instead, with the same allowance, so that the box behaves the same.
WRONG_DECOY_CODES = "verify-code-wrong-decoy"
# Sign-ups for an address that someone has verified, numbered: the "taken" waiting page is
# told it was replaced after two more, as a real sign-up is (emails.drop_older_waiting_sign_ups)
TAKEN_SIGN_UPS = "sign-ups-for-a-taken-address"


def _link_lifetime():
    from allauth.account import app_settings

    return 60 * 60 * 24 * app_settings.EMAIL_CONFIRMATION_EXPIRE_DAYS


def codes_spent(email):
    """Has this address had its day's wrong codes? Then no code is sent or accepted for
    it until tomorrow; the link in the email still works."""
    return blocked(WRONG_CODES, email.lower(), WRONG_CODES_A_DAY, 24 * 60 * 60)


def _wrong_codes_counter(request, state):
    """(scope, key) that this waiting page's wrong codes are counted against."""
    if state.get("kind") == "decoy":
        return WRONG_DECOY_CODES, address_key(client_ip(request))
    return WRONG_CODES, state["email"].lower()


def _spent(request, state):
    if codes_spent(state["email"]):
        return True
    scope, key = _wrong_codes_counter(request, state)
    return blocked(scope, key, WRONG_CODES_A_DAY, 24 * 60 * 60)


def _onward(request):
    """Where this request is heading: the form's own `next`, or, for the form after a first
    sign-in with a provider, where that sign-in was heading (allauth_forms.SocialSignupForm:
    that form carries no `next`, so a social sign-up on the way into an app got no code, M4-06)."""
    return get_next_redirect_url(request) or getattr(request, "argonauth_onward", "") or ""


def app_ahead(request):
    """The name of the app this browser is on its way into, or "": from the request
    itself (the sign-up or sign-in form carries `next`), or from what the waiting page
    remembered of it."""
    from oidc.views import app_for

    state = request.session.get(SESSION_KEY) or {}
    return app_for(_onward(request) or state.get("next"))


def client_ahead(request):
    """The client ID of the app this browser is on its way into (as app_ahead), or ""."""
    from urllib.parse import parse_qs, urlsplit

    from oidc.views import app_for

    state = request.session.get(SESSION_KEY) or {}
    onward = _onward(request) or state.get("next") or ""
    if not app_for(onward):
        return ""
    return (parse_qs(urlsplit(onward).query).get("client_id") or [""])[0]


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


# --- What a confirmation link says about the app (Q-07) ------------------------------------
LINK_APP_SALT = "argonauth.confirmation-link.app"


def sign_link_app(address_pk, client_id, has_code):
    """The note added to a verification link sent on the way into an app."""
    from django.core import signing

    return signing.dumps({"a": address_pk, "c": client_id, "k": 1 if has_code else 0}, salt=LINK_APP_SALT, compress=True)


def read_link_app(note, address_pk):
    """{"name": the app's name, "code": whether the email had a code}, for the link of the
    address row `address_pk`; None for no note, a note this site did not sign, one for
    another link, one older than the link itself may be, or an app that no longer exists."""
    from django.core import signing

    from oidc.clients import lookup

    if not note:
        return None
    try:
        data = signing.loads(note, salt=LINK_APP_SALT, max_age=_link_lifetime())
    except signing.BadSignature:
        return None
    if not isinstance(data, dict) or data.get("a") != address_pk:
        return None
    client = lookup(data.get("c"))
    return {"name": client.name, "code": bool(data.get("k"))} if client is not None else None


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


def _how_it_went(request, attempted):
    """What the page says about the mail just asked for: "sent", "held" (the network's
    day's allowance kept it back: adapter.send_mail) or "soon" (another went to the address
    within the minute, so allauth sent none: U2-20, M3-07). Worked out from the send alone,
    so the same for an address with an owner and one without."""
    if getattr(request, "argonauth_mail_held", False):
        return "held"
    return "sent" if attempted else "soon"


def waiting_on(request, user):
    """Called as the browser is sent to the "verify your email" page."""
    signing_up = getattr(request, "argonauth_signup_email", None) is not None
    seq = None
    if user is not None:
        address = EmailAddress.objects.filter(user=user, verified=False).order_by("-primary").first()
        email = address.email if address else ""
        kind = "account"
        display_name = getattr(user, "display_name", "")
    else:
        # Registering with an address that has an account, or a form caught as a bot's: the
        # page must look the same. The address is the form's own cleaned value (noted by
        # allauth_forms), never the raw POST: the social sign-up form's box is read-only, and
        # a browser does not send a read-only (disabled) box at all (re-check Q-06).
        email = (getattr(request, "argonauth_signup_email", "") or "").strip()
        kind = getattr(request, "argonauth_signup_kind", "decoy")
        display_name = getattr(request, "argonauth_signup_display_name", "")
        if email and kind == "taken":
            seq = ratelimit.hit(TAKEN_SIGN_UPS, email.lower(), _link_lifetime())
    if not email:
        request.session.pop(SESSION_KEY, None)
        return
    if kind == "decoy":
        mail = "sent"  # nothing went, and the page says it did: a bot is told nothing
    elif signing_up:
        mail = _how_it_went(request, getattr(request, "argonauth_verification_attempted", False))
    else:
        # A sign-in with the right password and the address not yet verified: whatever
        # was sent before is what the page refers to, unless the allowance held it back now
        mail = "held" if getattr(request, "argonauth_mail_held", False) else "sent"
    request.session[SESSION_KEY] = {
        "user": str(user.pk) if user is not None else None,
        "email": email,
        "kind": kind,
        "seq": seq,
        "mail": mail,
        # For Register Again, should this sign-up be replaced (typed_before_replaced)
        "display_name": display_name,
        # Where they were heading (an app's sign-in request, say), for sign_in_url below
        "next": _onward(request),
    }
    if app_ahead(request) and user is None and mail == "sent" and not _spent(request, request.session[SESSION_KEY]):
        # An address that already has an account, or a form the honeypot caught: no code
        # was sent, and the page must not show that. A code nobody was told stands in,
        # so that the box, the wrong answers and the running out of tries are all the same.
        # (Only where a new sign-up's mail would have carried one: not when none could go.)
        codes.issue(request, CODE, _bound("nobody", email), lifetime=CODE_LIFETIME)
    # No record of a send means one has just gone (or is treated as if it had)
    _stamp(email, only_if_missing=True)


def _state(request):
    state = request.session.get(SESSION_KEY)
    if not state:
        return None
    # A session from before `kind` was kept
    state.setdefault("kind", "account" if state.get("user") else "taken")
    state.setdefault("mail", "sent")
    return state


def replaced(state):
    """Was this sign-up dropped for a newer one with the same address (Decision 3)?
    The page then says so, and offers Register Again (re-check Q-08)."""
    from .models import User

    if state["kind"] == "account":
        return not User.objects.filter(pk=state["user"]).exists()
    if state["kind"] == "taken" and state.get("seq"):
        newer = ratelimit.used(TAKEN_SIGN_UPS, state["email"].lower()) - state["seq"]
        return newer >= emails.WAITING_SIGN_UPS_PER_ADDRESS
    return False


def typed_before_replaced(request):
    """{"email", "display_name"} as this browser typed them for a sign-up that has since been
    replaced (Register Again fills them in: U4-08); {} for anything else."""
    state = _state(request) if request is not None and hasattr(request, "session") else None
    if not state or not replaced(state):
        return {}
    return {"email": state["email"], "display_name": state.get("display_name", "")}


def _mail_held_today(request):
    """Is this network's day's allowance of mail still used up (adapter.send_mail)?"""
    return blocked("mail-caused", address_key(client_ip(request)), *settings.MAIL_CAUSED_PER_ADDRESS)


def waiting(request):
    """Who this browser is waiting on, with the seconds left before another send, or None."""
    state = _state(request)
    if not state:
        return None
    left = seconds_before_another(state["email"])
    bound = _bound(state["user"] or "nobody", state["email"])
    gone = replaced(state)
    spent = _spent(request, state)
    app = app_ahead(request)
    held = state["mail"] == "held"
    code = not gone and not spent and not held and codes.pending(request, CODE, bound)
    return {
        **state, "seconds_left": left, "app": app, "replaced": gone,
        "code": code,
        # Said on the page in place of the box, so that Send Again is not pressed for a code that will not come
        "codes_spent": spent and bool(app) and not gone,
        # The code was used up by wrong tries, or ran out: the page says so where the box was
        "code_gone": bool(app) and not code and not spent and not gone and state["mail"] == "sent",
        "register_again_url": register_again_url(request),
        # The mail was held back and still would be: Send Again cannot send, and there is no
        # link to have opened elsewhere, so neither is offered (U4-12)
        "held_today": held and _mail_held_today(request),
    }


def poll(request):
    """For the waiting page's script: "confirmed" (the address was verified somewhere else,
    and the page should move on), "replaced", "none" (nothing is waited on any more) or
    "waiting"."""
    state = _state(request)
    if not state:
        return "none"
    if verified_elsewhere(request):
        return "confirmed"
    return "replaced" if replaced(state) else "waiting"


def enter_code(request, typed):
    """The code box on the waiting page. Returns (response, error): the response to send
    when the code was right (the person is signed in and on their way), or None and the
    sentence to show beside the box. Whatever else happened (the code used up, the day's
    codes spent, the sign-up replaced) the page itself says, in place of the box."""
    state = _state(request)
    wrong = _("That isn't the code from the email. Check it and try again.")
    if not state or replaced(state):
        return None, None  # a replaced sign-up's code is no guess at anything, and not counted
    scope, key = _wrong_codes_counter(request, state)
    if _spent(request, state):
        codes.discard(request, CODE)
        return None, None
    bound = _bound(state["user"] or "nobody", state["email"])
    if not codes.pending(request, CODE, bound):
        return None, None
    address = None
    if state["user"]:
        address = EmailAddress.objects.filter(user_id=state["user"], email=state["email"].lower(), verified=False).first()
    if not codes.check(request, CODE, typed, bound) or address is None:
        superseded = codes.was_replaced(request, CODE, typed, bound)
        if not allow(scope, key, WRONG_CODES_A_DAY, 24 * 60 * 60) or _spent(request, state):
            codes.discard(request, CODE)
            return None, None
        if not codes.pending(request, CODE, bound):
            return None, None
        if superseded:
            return None, _("That code was replaced by a newer email. Enter the code from the newest one.")
        return None, wrong
    # Exactly what pressing Confirm on the emailed link does in this browser: verify, sign
    # in (it is the browser that registered), and go where the person was going
    onward = state.get("next") or ""
    verified, response = email_verification.verify_email_and_resume(request, EmailConfirmationHMAC.create(address))
    if not verified:
        return None, None  # verified by another account in the meantime: allauth has said so
    request.session.pop(SESSION_KEY, None)
    return response or redirect(onward or "account_login"), None


def verified_elsewhere(request):
    """True if the address this browser is waiting on has since been verified, which then
    happened somewhere else (the link opened on a phone, say): in this browser, pressing
    Confirm signs the person in and they never see the waiting page again."""
    state = request.session.get(SESSION_KEY)
    if not state or not state["user"]:
        return False
    return EmailAddress.objects.filter(user_id=state["user"], email=state["email"].lower(), verified=True).exists()


def carry_on(request):
    """The address this browser was waiting on has been verified somewhere else: carry on
    as pressing Confirm here would have (M-06, Q-07). The sign-in this browser began
    (registering, or the right password at sign-in) is still waiting at allauth's "verify
    your email" step: it is resumed, so that its later steps (two-factor) still run and it
    ends where it was going (the app). Only that sign-in, of that account: allauth's own
    rule for signing in on confirmation. Past its time (allauth's LOGIN_TIMEOUT), the
    sign-in page, carrying on afterwards to the same place."""
    from django.contrib import messages

    from allauth.account.stages import EmailVerificationStage, LoginStageController

    state = request.session.get(SESSION_KEY) or {}
    stage = LoginStageController.enter(request, EmailVerificationStage.key)
    if stage is not None and stage.login.user is not None and str(stage.login.user.pk) == str(state.get("user")):
        response = stage.exit()  # the state is still there, so add_message knows there is an app ahead
        request.session.pop(SESSION_KEY, None)
        return response
    url = sign_in_url(request)
    request.session.pop(SESSION_KEY, None)
    messages.success(request, _("Your email address is verified. Sign in to carry on."))
    return redirect(url)


def sign_in_url(request):
    """The sign-in page, carrying on afterwards to wherever this browser was heading."""
    state = request.session.get(SESSION_KEY) or {}
    url = reverse("account_login")
    return f"{url}?{urlencode({'next': state['next']})}" if state.get("next") else url


def register_again_url(request):
    """The sign-up page, carrying on afterwards to wherever this browser was heading."""
    state = request.session.get(SESSION_KEY) or {}
    url = reverse("account_signup")
    return f"{url}?{urlencode({'next': state['next']})}" if state.get("next") else url


def seconds_before_another(email):
    """How long until another verification email may go to `email`; 0 for now."""
    sent_at = cache.get(_stamp_key(email))
    return 0 if sent_at is None else max(0, int(settings.RESEND_SECONDS - (time.time() - sent_at) + 0.999))


def send_again(request):
    """Send Again. Returns (address, outcome), or None if there is nothing to send.
    The outcome is "sent", "held", "soon", "early" (pressed before the wait was out:
    two tabs, a script; nothing more is sent) or "replaced" (nothing is sent: Q-08).
    Every branch below ends the same way for the person: the same outcome for the same
    send, a code (real or standing in) on the way into an app, one mail rendered (Q-05)."""
    state = waiting(request)
    if not state:
        return None
    email = state["email"]
    if state["replaced"]:
        return email, "replaced"
    if state["seconds_left"] > 0:
        return email, "early"
    attempted = False
    if state["kind"] == "account":
        address = EmailAddress.objects.filter(user_id=state["user"], email__iexact=email, verified=False).first()
        if address is not None:
            # Writes the mail and, on the way into an app, starts its code (code_for_email)
            attempted = email_verification.send_verification_email_to_address(request, address)
    elif state["kind"] == "taken":
        if email_verification.handle_verification_email_rate_limit(request, email):
            attempted = True
            get_adapter().send_account_already_exists_mail(email)
            if app_ahead(request) and not _spent(request, state):
                codes.issue(request, CODE, _bound("nobody", email), lifetime=CODE_LIFETIME)
    else:
        # A form caught by the honeypot: nothing is sent at all, and the page says it was
        attempted = True
        if app_ahead(request) and not _spent(request, state):
            codes.issue(request, CODE, _bound("nobody", email), lifetime=CODE_LIFETIME)
    _stamp(email)
    outcome = "sent" if state["kind"] == "decoy" else _how_it_went(request, attempted)
    stored = request.session[SESSION_KEY]
    if outcome != "soon" or stored.get("mail") != "sent":
        stored["mail"] = outcome
        request.session.modified = True
    return email, outcome
