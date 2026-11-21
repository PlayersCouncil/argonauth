from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from . import connect_existing  # noqa: F401  (registers its signal receiver)
