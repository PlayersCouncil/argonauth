"""Local development data: people, links and app registrations with known
secrets, so the Gemp and Red Book integrations have something to sign in to.
Refuses to run unless ARGONAUTH_LOCAL is on. Safe to re-run."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from allauth.account.models import EmailAddress

from accounts.models import User
from links.services import create_link
from oidc.clients import save_client

PASSWORD = "argonauth-dev-password"

# username, display name, staff, [(system, external id, external name, proof)]
PEOPLE = [
    ("admin", "Admin", True, []),
    ("frodo", "Frodo Baggins", False, [
        ("gemp", "900001", "Frodo", "password"),
        ("gemp", "900002", "Underhill", "created"),
        ("tlhh", "881", "frodo_b", "email"),
        ("cc", "42", "FrodoOfTheShire", "password"),
    ]),
    ("sam", "Samwise", False, [("gemp", "900003", "SamGamgee", "session")]),
    ("pippin", "Peregrin Took", False, []),  # no links: the "do you already play here?" case
]

# client id, name, secret, redirect addresses, post-logout addresses, asserts for, sees
CLIENTS = [
    ("reference-client", "Reference Client", "reference-client-secret",
     ["http://localhost:1632/callback"], ["http://localhost:1632/"],
     "gemp", {"gemp": "all", "tlhh": "all", "cc": "all"}),
    ("gemp-dev", "Gemp (dev)", "gemp-dev-secret",
     ["http://localhost:17001/gemp-lotr-server/argonauth/callback"], ["http://localhost:17001/gemp-lotr/"],
     "gemp", {"gemp": "all"}),
    ("redbook-dev", "Red Book (dev)", "redbook-dev-secret",
     ["http://localhost:1524/login/callback"], ["http://localhost:1524/"],
     "", {"tlhh": "all", "cc": "all", "gemp": "primary"}),
]


class Command(BaseCommand):
    help = "Create local development users, links and clients (local mode only)"

    def handle(self, *args, **options):
        if not settings.LOCAL:
            raise CommandError("seed_dev is for local development: it creates accounts with published passwords.")
        for username, display_name, staff, links in PEOPLE:
            email = f"{username}@example.com"
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"display_name": display_name, "email": email, "is_staff": staff, "is_superuser": staff},
            )
            if created:
                user.set_password(PASSWORD)
                user.save()
                EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
            for system, external_id, name, proof in links:
                create_link(
                    user=user, system=system, external_id=external_id, external_name=name,
                    proof=proof, linked_by="seed_dev", by_admin=True,
                )
        for client_id, name, secret, redirects, post_logout, system, visible in CLIENTS:
            save_client(
                client_id=client_id, name=name, secret=secret, redirect_uris=redirects,
                post_logout_uris=post_logout, system=system, visible=visible,
            )
        self.stdout.write(
            f"seed_dev: users {', '.join(p[0] for p in PEOPLE)} (password: {PASSWORD}); "
            f"clients {', '.join(c[0] for c in CLIENTS)}. See docs/INTEGRATING.md."
        )
