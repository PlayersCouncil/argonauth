from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from . import connect_existing, events, username_requests  # noqa: F401  (the first two register signal receivers)

        username_requests.register()
