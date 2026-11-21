from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from accounts import views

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
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    urlpatterns += staticfiles_urlpatterns()
