from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic import RedirectView

from allauth.account import views as allauth_account
from allauth.account.decorators import secure_admin_login

from accounts import views


def _admin_login(request, extra_context=None):
    """/admin/login/ never shows or processes Django's own admin login form. That form
    checks a password outside the site's sign-in (no wait, no count) and, if right, signs
    the browser in as that staff account with no second step (audit N4-K3-02, W-09). A
    signed-in staff member is sent to the admin (or a safe `next`); everyone else is
    handled by secure_admin_login, around this: sent to the site's sign-in, or 403."""
    from django.shortcuts import redirect

    from allauth.account.utils import get_next_redirect_url

    return redirect(get_next_redirect_url(request) or "admin:index")


# The admin signs in through the ordinary sign-in page, so its rate limits and
# the two-factor step apply; Django's own admin login form is never shown or processed.
admin.site.login = secure_admin_login(_admin_login)
# The admin wears the site's header, footer and colours (templates/admin/base_site.html)
admin.site.site_title = "PC Accounts Admin"
admin.site.site_header = "PC Accounts Admin"
admin.site.index_title = "Admin Dashboard"
admin.site.enable_nav_sidebar = False

def _favicon(request):
    """Browsers ask for /favicon.ico whatever a page names (a JSON answer, an error page from
    nginx): sent to the site's own icon instead of a 404 (U4, "Also seen")."""
    from django.shortcuts import redirect
    from django.templatetags.static import static

    return redirect(static("favicon.svg"))


urlpatterns = [
    path("", views.profile, name="profile"),
    path("favicon.ico", _favicon),
    path("username/", views.username_request, name="username_request"),
    path("privacy/", views.privacy, name="privacy"),
    # Before allauth's own URLs: the "you already have an account" step of a social login
    path("accounts/connect-existing/", views.connect_existing_view, name="connect_existing"),
    # The admin's own "change your password" pages are the site's: there the old password
    # meets the wrong-password wait, and the change is logged and mailed (audit Q-15)
    path("admin/password_change/", RedirectView.as_view(pattern_name="account_change_password")),
    path("admin/password_change/done/", RedirectView.as_view(pattern_name="account_change_password")),
    # ...and so is its sign-out: the site's page says the browser is still recognised and
    # offers Forget This Browser, where Django's thanks you for your time (fifth pass N5-L3-04)
    path("admin/logout/", allauth_account.logout),
    path("admin/", admin.site.urls),
    # Ahead of allauth's page at the same address: ours has the Send Again button
    path("accounts/confirm-email/", views.verification_sent, name="account_email_verification_sent"),
    path("accounts/confirm-email/send-again/", views.verification_send_again, name="verification_send_again"),
    path("accounts/confirm-email/code/", views.verification_code, name="verification_code"),
    path("accounts/confirm-email/status/", views.verification_status, name="verification_status"),
    re_path(r"^accounts/confirm-email/(?P<key>[-:\w]+)/$", views.ConfirmEmail.as_view(), name="account_confirm_email"),
    # Ahead of allauth's: an emailed code instead of the password, for accounts without one only
    path(
        "accounts/reauthenticate/code/",
        views.reauthentication_code(allauth_account.request_reauthentication_code),
        name="account_request_reauthentication_code",
    ),
    path(
        "accounts/reauthenticate/code/confirm/",
        views.reauthentication_code(allauth_account.confirm_reauthentication_code),
        name="account_confirm_reauthentication_code",
    ),
    # Ahead of allauth's Sessions page: ours also lists recognised browsers (Decision 13)
    path("accounts/sessions/", views.Sessions.as_view(), name="usersessions_list"),
    path("accounts/sessions/forget/", views.forget_recognised, name="forget_recognised"),
    path("accounts/forget-this-browser/", views.forget_this_browser, name="forget_this_browser"),
    # Google's one-tap sign-in (a token posted from the page) is not used: no such address
    path("accounts/google/login/token/", views.not_offered),
    path("accounts/", include("allauth.urls")),
    # Discovery document, signing keys, authorize/token/userinfo/logout: listed by hand
    path("", include("oidc.urls")),
    path("", include("links.urls")),
    path("", include("modqueue.urls")),
    path("language/", views.choose_language, name="choose_language"),
]

if "allauth.socialaccount.providers.dummy" in settings.INSTALLED_APPS:
    # Local only (settings refuse the provider elsewhere): our own, simpler stand-in
    # sign-in page, ahead of allauth's six-field one at the same address.
    from accounts import dev_provider

    urlpatterns.insert(0, path("accounts/dummy/authenticate/", dev_provider.authenticate))

if settings.SERVE_STATIC:
    # Local only (settings refuse it elsewhere): no nginx on a dev box, so the
    # collected files are served from here. On the droplet nginx serves them.
    import re

    from django.urls import re_path
    from django.views.static import serve

    _content_named = re.compile(r"\.[0-9a-f]{12}\.[a-z0-9]+$")

    def _static(request, path):
        response = serve(request, path, document_root=settings.STATIC_ROOT)
        if _content_named.search(path):
            # The name changes whenever the contents do, so this copy is good for ever
            response["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    urlpatterns.append(re_path(r"^static/(?P<path>.*)$", _static))

# Error pages that a request body nobody can read cannot turn into a server error
# (argonauth/errorpages.py, audit S-07)
handler400 = "argonauth.errorpages.bad_request"
handler403 = "argonauth.errorpages.permission_denied"
handler404 = "argonauth.errorpages.page_not_found"
handler500 = "argonauth.errorpages.server_error"
