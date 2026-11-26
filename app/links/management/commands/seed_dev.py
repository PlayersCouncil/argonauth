"""Local development data: people, links and app registrations with known
secrets, so the Gemp and Red Book integrations have something to sign in to.
Refuses to run unless ARGONAUTH_LOCAL is on. Safe to re-run."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from django.core.management import call_command

from allauth.account.models import EmailAddress
from allauth.mfa.totp.internal.auth import TOTP
from allauth.mfa.utils import is_mfa_enabled

from accounts.models import User
from links.services import create_link
from oidc.clients import save_client

PASSWORD = "argonauth-dev-password"
# The dev admin's authenticator secret. Add it to an authenticator app, or use `manage.py dev_admin_code`.
DEV_ADMIN_TOTP_SECRET = "ARGONAUTHDEVADMINSECRETAAAAAAAAA"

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

# client id, name, secret, redirect addresses, post-logout addresses, asserts for, sees, which site it is
CLIENTS = [
    ("reference-client", "Reference Client", "reference-client-secret",
     ["http://localhost:1632/callback"], ["http://localhost:1632/"],
     "gemp", {"gemp": "all", "tlhh": "all", "cc": "all"}, ""),
    ("gemp-dev", "GEMP (dev)", "gemp-dev-secret",
     ["http://localhost:17001/gemp-lotr-server/argonauth/callback"], ["http://localhost:17001/gemp-lotr/ng/login"],
     "gemp", {"gemp": "all"}, "gemp"),
    ("redbook-dev", "RedBook (dev)", "redbook-dev-secret",
     ["http://localhost:1300/login/callback"], ["http://localhost:1300/"],
     "", {"tlhh": "all", "cc": "all", "gemp": "primary"}, "redbook"),
]


class Command(BaseCommand):
    help = "Create local development users, links and clients (local mode only)"

    def handle(self, *args, **options):
        # Checked here as well as in settings: this command must never depend on one switch
        if not settings.LOCAL or settings.HTTPS or not settings.SITE_URL.startswith(("http://localhost", "http://127.0.0.1", "http://testserver")):
            raise CommandError("seed_dev is for local development: it creates accounts with published passwords.")
        # The clients first: a link made below makes the account known to the site whose
        # client speaks for its system (accounts/notices.py, known_through_link)
        for client_id, name, secret, redirects, post_logout, system, visible, site in CLIENTS:
            save_client(
                client_id=client_id, name=name, secret=secret, redirect_uris=redirects,
                post_logout_uris=post_logout, system=system, visible=visible, site=site,
            )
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
        # Staff must have two-factor to use the admin, so the dev admin gets a known secret.
        # `manage.py dev_admin_code` prints the current code for it.
        admin = User.objects.get(username="admin")
        if not is_mfa_enabled(admin):
            TOTP.activate(admin, DEV_ADMIN_TOTP_SECRET)
        call_command("import_reserved_names", stdout=self.stdout)
        # Something waiting in the mod queue, so the queue is not empty on a first look
        from accounts import username_requests

        pippin = User.objects.get(username="pippin")
        if not username_requests.pending_for(pippin) and not User.objects.filter(username__iexact="Peregrin").exists():
            username_requests.request_change(pippin, "Peregrin", "Seeded example: it's my proper name.")

        self.stdout.write(
            f"seed_dev: users {', '.join(p[0] for p in PEOPLE)} (password: {PASSWORD}); "
            f"clients {', '.join(c[0] for c in CLIENTS)}. See docs/INTEGRATING.md."
        )
