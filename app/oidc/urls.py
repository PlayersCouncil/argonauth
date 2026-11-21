"""The sign-in provider's endpoints, listed by hand instead of include()d.

allauth's own URL list always routes the device flow and token revocation, and
adds introspection and client registration when settings allow. Listing the
endpoints here means a flow exists only if someone writes a line for it.
The names and namespaces match allauth's, which reverses them internally.
"""
from django.urls import include, path

from allauth.idp.oidc import views as allauth_views

from . import views

_oidc = (
    [
        path(".well-known/openid-configuration", views.configuration, name="configuration"),
        path(".well-known/jwks.json", allauth_views.jwks, name="jwks"),
        path("identity/o/authorize", views.authorization, name="authorization"),
        path("identity/o/logout", allauth_views.logout, name="logout"),
        path("identity/o/api/token", views.token, name="token"),
        path("identity/o/api/userinfo", allauth_views.user_info, name="userinfo"),
    ],
    "oidc",
)

urlpatterns = [path("", include(_oidc))]
app_name = "idp"
