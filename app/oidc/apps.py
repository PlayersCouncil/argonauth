from django.apps import AppConfig


class OidcConfig(AppConfig):
    name = "oidc"
    label = "argonauth_oidc"
    verbose_name = "Sign-In Provider"

    def ready(self):
        from . import freshness  # noqa: F401  (stamps every sign-in into its session)
