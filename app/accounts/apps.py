from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from . import connect_existing, events  # noqa: F401  (register their signal receivers)
