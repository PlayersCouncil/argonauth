from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.translation import gettext as _

# Everything from this origin only; nothing inline. The two exceptions:
#   img-src data:   the two-factor QR code is an inline SVG image
#   form-action     deliberately absent. Browsers apply it to the redirects that
#                   follow a form post, and signing in ends in exactly that: a
#                   redirect to the app, or to Discord or Google.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "object-src 'none'",
    ]
)


class SecurityHeadersMiddleware:
    """Headers Django's SecurityMiddleware does not set."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        # Account pages and token responses are never to be kept by a browser or proxy
        if not request.path.startswith(settings.STATIC_URL) and not request.path.startswith("/.well-known/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


class StaffTwoFactorMiddleware:
    """Staff may use the admin and the mod queue only with two-factor sign-in switched on
    (decision D5), and only in a browser session that has itself given a code.

    The second half matters when two-factor is switched on after a session began: a
    session opened with the password alone, by whoever had it, would otherwise be let in
    the moment the account gained an authenticator (audit R-17). Such a session is asked
    for a code once, and then carries on to where it was going.
    """

    PATHS = ("/admin/", "/moderation/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if request.path.startswith(self.PATHS) and user is not None and user.is_authenticated and user.is_staff:
            from allauth.account.internal.flows.login import get_authentication_records
            from allauth.mfa.utils import is_mfa_enabled

            if not is_mfa_enabled(user):
                messages.error(
                    request, _("Staff accounts must switch on two-factor authentication before using the admin.")
                )
                return redirect("mfa_index")
            if not any(record.get("method") == "mfa" for record in get_authentication_records(request, user)):
                return redirect(f"{reverse('mfa_reauthenticate')}?{urlencode({'next': request.get_full_path()})}")
        return self.get_response(request)
