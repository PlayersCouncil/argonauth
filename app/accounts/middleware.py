from django.conf import settings
from django.shortcuts import redirect
from django.utils import translation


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
    """A session with nobody signed in is short-lived (settings.ANONYMOUS_SESSION_AGE);
    it gets the ordinary thirty days once someone signs in to it. Without this, every
    press of a "Log in with" button by a stranger left a row for thirty days (audit R-09)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        session = getattr(request, "session", None)
        if session is None or session.is_empty():
            return response
        short = settings.ANONYMOUS_SESSION_AGE
        marked = session.get("_session_expiry") == short
        if not request.user.is_authenticated:
            if not marked:
                session.set_expiry(short)
        elif marked:
            session.set_expiry(settings.SESSION_COOKIE_AGE)
        return response
