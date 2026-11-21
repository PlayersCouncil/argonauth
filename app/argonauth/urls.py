from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from allauth.account.decorators import secure_admin_login

from accounts import views

# The admin signs in through the ordinary sign-in page, so its rate limits and
# the two-factor step apply; Django's own admin login form is never shown.
admin.site.login = secure_admin_login(admin.site.login)

urlpatterns = [
    path("", views.profile, name="profile"),
    path("privacy/", views.privacy, name="privacy"),
    # Before allauth's own URLs: the "you already have an account" step of a social login
    path("accounts/connect-existing/", views.connect_existing_view, name="connect_existing"),
    path("admin/", admin.site.urls),
    path("accounts/", include("allauth.urls")),
    # Discovery document, signing keys, authorize/token/userinfo/logout: listed by hand
    path("", include("oidc.urls")),
    path("", include("links.urls")),
    path("i18n/", include("django.conf.urls.i18n")),
]

if settings.SERVE_STATIC:
    # Local only (settings refuse it elsewhere): no nginx on a dev box, so the
    # collected files are served from here. On the droplet nginx serves them.
    from django.urls import re_path
    from django.views.static import serve

    urlpatterns.append(re_path(r"^static/(?P<path>.*)$", serve, {"document_root": settings.STATIC_ROOT}))
