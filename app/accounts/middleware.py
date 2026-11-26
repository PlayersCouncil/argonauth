from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.utils import translation
from django.utils.translation import gettext as _


class AccountLanguageMiddleware:
    """A signed-in person sees the language saved on their account, whatever
    the browser asks for. Signed-out visitors get LocaleMiddleware's choice
    (the language picker's cookie, then the browser's preference)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            translation.activate(user.language)
            request.LANGUAGE_CODE = translation.get_language()
        response = self.get_response(request)
        if user is not None and user.is_authenticated:
            response.headers.setdefault("Content-Language", request.LANGUAGE_CODE)
        return response


class StalePendingSignInMiddleware:
    """Someone has given the right password and is waiting at the two-factor
    step when their two-factor is removed (an admin did it for them: that is
    exactly when it happens) or their account is disabled.

    allauth then sends the two-factor page to the sign-in page, and the sign-in
    page back to the two-factor page, for ever. This forgets the half-finished
    sign-in instead, so the next page is an ordinary sign-in form.

    Found by the browser test for ADM-09. Uses allauth's internal `stagekit`;
    tests/test_mod_queue.py fails if an allauth upgrade moves it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith("/accounts/") and not request.user.is_authenticated:
            from allauth.account.internal import stagekit
            from allauth.mfa.utils import is_mfa_enabled

            login = stagekit.unstash_login(request, peek=True)
            if login is not None and login.user is not None and login.user.pk:
                user = type(login.user).objects.filter(pk=login.user.pk).first()
                at_two_factor = request.path.startswith("/accounts/2fa/")
                if user is None or not user.is_active or (at_two_factor and not is_mfa_enabled(user)):
                    stagekit.clear_login(request)
                    return redirect("account_login")
        return self.get_response(request)


class AnonymousSessionMiddleware:
    """How long a session lasts without use depends on whose it is. Nobody's (someone
    part-way through signing in, or a stranger who pressed a "Log in with" button) is
    short-lived, settings.ANONYMOUS_SESSION_AGE: without that, every such press left a
    row for months (audit R-09). A member's lasts settings.SESSION_COOKIE_AGE, in step with
    the Council's other sites. A staff member's also opens the admin, so it is shorter:
    settings.STAFF_SESSION_AGE.

    The staff length is also applied on the way in: a session unused for longer than a staff
    session lasts, whose account has since been made staff, is over before it is served,
    exactly as it would have been had the account been staff all along. Applied only on the
    way out, a member's session idle for 100 days opened the admin on its first request after
    the promotion (fourth pass W-12)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.is_staff and self._idle(request.session) > settings.STAFF_SESSION_AGE:
            from django.contrib.auth import logout

            logout(request)
            # Said by SignedOutElsewhereMiddleware, in place of its guess at the cause
            request.signed_out_because = _(
                "You were signed out, because this browser had not been used for a while. Sign in again to carry on."
            )
        response = self.get_response(request)
        session = getattr(request, "session", None)
        if session is None or session.is_empty():
            return response
        if not request.user.is_authenticated:
            wanted = settings.ANONYMOUS_SESSION_AGE
        elif request.user.is_staff:
            wanted = settings.STAFF_SESSION_AGE
        else:
            wanted = settings.SESSION_COOKIE_AGE
        # (A session with no length of its own lasts SESSION_COOKIE_AGE: nothing to set)
        if session.get("_session_expiry", settings.SESSION_COOKIE_AGE) != wanted:
            session.set_expiry(wanted)
        return response

    @staticmethod
    def _idle(session):
        """Seconds since the session was last used: its stored end, less the length it was
        given then (sessions slide, SESSION_SAVE_EVERY_REQUEST). 0 if it is not stored."""
        from datetime import timedelta

        from django.contrib.sessions.models import Session
        from django.utils import timezone

        if not session.session_key:
            return 0
        ends = Session.objects.filter(session_key=session.session_key).values_list("expire_date", flat=True).first()
        if ends is None:
            return 0
        last_used = ends - timedelta(seconds=session.get_expiry_age(expiry=session.get("_session_expiry"), modification=ends))
        return (timezone.now() - last_used).total_seconds()


class SignedOutElsewhereMiddleware:
    """A browser signed out from somewhere else is told why (audit U-23).

    A password change signs out every other browser, as do Sessions → Sign Out Other
    Sessions and an admin switching the account off. Such a browser's next click used to
    land on the sign-in page with no word of explanation.

    While someone is signed in, their browser carries a cookie that says only "signed in
    here", renewed with the session (settings.SIGNED_IN_COOKIE_NAME). Signing out in this
    browser removes it. A page asked for without anyone signed in but with the cookie
    still there was therefore signed out from elsewhere: it gets a message, and the
    cookie goes. The cookie decides nothing else.
    """

    SKIP = ("/identity/o/api/", "/api/", "/static/", "/.well-known/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        name = settings.SIGNED_IN_COOKIE_NAME
        marked = request.COOKIES.get(name) == "1"
        was_in = request.user.is_authenticated
        told = marked and not was_in and request.method == "GET" and not request.path.startswith(self.SKIP)
        if told:
            # A form sent from such a browser (a GET is what follows it) waits until then.
            # Signed out by an admin's remedy, switching off or deleting: told that cause
            # (accounts/signout.py, audit U4-06); otherwise a password change or another browser.
            from . import signout

            messages.info(
                request,
                getattr(request, "signed_out_because", None)
                or signout.why_signed_out(request)
                or _("You were signed out, because your password was changed or this browser was signed out from another one. Sign in again to carry on."),
            )
        response = self.get_response(request)
        if request.user.is_authenticated:
            response.set_cookie(
                name, "1", max_age=settings.SESSION_COOKIE_AGE, secure=settings.SESSION_COOKIE_SECURE,
                httponly=True, samesite="Lax",
            )
        elif told or (marked and was_in):  # told, or signed out here and now
            response.delete_cookie(name, samesite="Lax")
        return response


class RecognisedBrowserMiddleware:
    """Writes the cookie of a browser that has just completed a sign-in (accounts/recognised.py).
    The sign-in itself is noticed from Django's user_logged_in signal, which has no response
    to put a cookie on."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "argonauth_recognise", None)
        if user is not None and user.is_authenticated and user.is_active:
            from . import recognised

            recognised.remember(request, response, user)
        return response
