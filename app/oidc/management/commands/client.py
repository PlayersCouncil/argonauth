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

        save = sub.add_parser("save", help="Create a client, or replace an existing one's settings")
        save.add_argument("client_id", help="e.g. gemp, redbook, wiki")
        save.add_argument("--name", required=True, help="Shown on Argonauth's pages, e.g. 'Gemp'")
        save.add_argument(
            "--redirect-uri", action="append", required=True, dest="redirect_uris",
            help="Exact callback address; repeat for more than one",
        )
        save.add_argument(
            "--post-logout-uri", action="append", default=[], dest="post_logout_uris",
            help="Exact address Argonauth may return to after sign-out; repeatable",
        )
        save.add_argument(
            "--system", default="", choices=["", *SYSTEMS],
            help="The system this app may assert links for through the Link API",
        )
        save.add_argument(
            "--visible", action="append", default=[],
            help="A system whose links this app is shown, e.g. gemp, or gemp:primary for the primary only; repeatable",
        )

        sub.add_parser("list", help="Show every client")
        rotate = sub.add_parser("rotate-secret", help="Replace a client's secret")
        rotate.add_argument("client_id")

    def handle(self, *args, **options):
        getattr(self, "_" + options["action"].replace("-", "_"))(options)

    def _save(self, options):
        try:
            client, secret = save_client(
                client_id=options["client_id"], name=options["name"],
                redirect_uris=options["redirect_uris"], post_logout_uris=options["post_logout_uris"],
                system=options["system"], visible=parse_visible(options["visible"]),
            )
        except ValidationError as e:
            raise CommandError("; ".join(e.messages))
        self.stdout.write(f"Saved client '{client.pk}'.")
        if secret:
            self.stdout.write(f"Client secret (shown once, stored hashed): {secret}")
        else:
            self.stdout.write("Secret unchanged. To replace it: client rotate-secret " + client.pk)

    def _list(self, options):
        for client in Client.objects.order_by("pk"):
            profile = getattr(client, "argonauth", None)
            self.stdout.write(f"{client.pk}  ({client.name})")
            for uri in client.get_redirect_uris():
                self.stdout.write(f"    redirect     {uri}")
            for uri in client.get_post_logout_redirect_uris():
                self.stdout.write(f"    post-logout  {uri}")
            self.stdout.write(f"    scopes       {' '.join(client.get_scopes())}")
            self.stdout.write(f"    asserts      {profile.system if profile and profile.system else '-'}")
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
