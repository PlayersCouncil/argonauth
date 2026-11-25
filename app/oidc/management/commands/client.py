from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from allauth.idp.oidc.models import Client

from links.systems import SYSTEMS
from oidc.clients import parse_visible, rotate_secret, save_client


class Command(BaseCommand):
    help = (
        "Manage the apps that may sign people in with Argonauth. This command is the only way "
        "to create or change one. Every client gets the same single flow (authorization code "
        "with PKCE, no refresh tokens) and exact redirect addresses."
    )

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest="action", required=True)

        save = sub.add_parser(
            "save",
            help="Create a client, or change an existing one. For an existing client, --post-logout-uri, "
                 "--system and --visible keep what is registered when left out; give 'none' to remove.",
        )
        save.add_argument("client_id", help="e.g. gemp, redbook, wiki")
        save.add_argument("--name", required=True, help="Shown on Argonauth's pages, e.g. 'GEMP'")
        save.add_argument(
            "--redirect-uri", action="append", required=True, dest="redirect_uris",
            help="Exact callback address; repeat for more than one",
        )
        save.add_argument(
            "--post-logout-uri", action="append", default=None, dest="post_logout_uris",
            help="Exact address Argonauth may return to after sign-out; repeatable. 'none' removes them all",
        )
        save.add_argument(
            "--system", default=None, choices=["none", *SYSTEMS],
            help="The system this app may assert links for through the Link API. 'none' removes it",
        )
        save.add_argument(
            "--site", default=None, choices=["none", *settings.NOTIFY_SITES],
            help="Which of the Council's sites this app is: a sign-in to it lets that site be told when the "
                 "account changes. Several clients (a dev and a live one) may be one site. A new client left "
                 "without it takes it from its ID (gemp, gemp-dev: gemp); 'none' for an app that is no site",
        )
        save.add_argument(
            "--visible", action="append", default=None,
            help="A system whose links this app is shown, e.g. gemp, or gemp:primary for the primary only; "
                 "repeatable. 'none' removes them all",
        )

        sub.add_parser("list", help="Show every client")
        rotate = sub.add_parser("rotate-secret", help="Replace a client's secret")
        rotate.add_argument("client_id")

    def handle(self, *args, **options):
        getattr(self, "_" + options["action"].replace("-", "_"))(options)

    def _save(self, options):
        def given(value, empty):
            # Left out: None (keep what is registered). "none": the empty value.
            if value is None:
                return None
            return empty if value in ("none", ["none"]) else value

        visible = given(options["visible"], [])
        try:
            client, secret = save_client(
                client_id=options["client_id"], name=options["name"],
                redirect_uris=options["redirect_uris"], post_logout_uris=given(options["post_logout_uris"], []),
                system=given(options["system"], ""), site=given(options["site"], ""), visible=None if visible is None else parse_visible(visible),
            )
        except ValidationError as e:
            raise CommandError("; ".join(e.messages))
        self.stdout.write(f"Saved client '{client.pk}'. It now stands as:")
        self._show(client)
        if secret:
            self.stdout.write(f"Client secret (shown once, stored hashed): {secret}")
        else:
            self.stdout.write("Secret unchanged. To replace it: client rotate-secret " + client.pk)

    def _list(self, options):
        for client in Client.objects.order_by("pk"):
            self.stdout.write(f"{client.pk}  ({client.name})")
            self._show(client)

    def _show(self, client):
        profile = getattr(client, "argonauth", None)
        for uri in client.get_redirect_uris():
            self.stdout.write(f"    redirect     {uri}")
        for uri in client.get_post_logout_redirect_uris():
            self.stdout.write(f"    post-logout  {uri}")
        self.stdout.write(f"    scopes       {' '.join(client.get_scopes())}")
        self.stdout.write(f"    asserts      {profile.system if profile and profile.system else '-'}")
        self.stdout.write(f"    site         {profile.site if profile and profile.site else '-'}")
        visible = profile.visible_systems if profile else {}
        self.stdout.write(
            "    sees         " + (", ".join(f"{k} ({v})" for k, v in visible.items()) or "-")
        )

    def _rotate_secret(self, options):
        try:
            secret = rotate_secret(options["client_id"])
        except Client.DoesNotExist:
            raise CommandError(f"No client '{options['client_id']}'.")
        self.stdout.write(f"New client secret (shown once, stored hashed): {secret}")
