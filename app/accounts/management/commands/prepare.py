"""Everything an installation needs done before it can serve, done at every container start.

    manage.py prepare

The container's entrypoint runs this before the web server, so that starting the container
is the whole of setting one up and of upgrading it. Each step does nothing when there is
nothing to do:

  1. Database migrations, and the cache table.
  2. The key that signs login tokens: made if the installation is new. A database that
     already has accounts and no key is a mislaid secrets folder, and is refused, since a
     silently made new key would not be the one the apps and the backups expect.
  3. The words nobody may register as a username (settings.RESERVED_USERNAMES).
  4. The apps docker/.env declares (oidc/declared.py).
  5. The first admin docker/.env names (accounts/first_admin.py).
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from accounts import first_admin
from accounts.admins import Refused
from accounts.models import User
from oidc import declared


class Command(BaseCommand):
    help = "Bring this installation up to date: migrations, signing key, reserved names, declared apps, first admin"

    def say(self, line=""):
        self.stdout.write(f"prepare: {line}".rstrip())

    def handle(self, *args, **options):
        call_command("migrate", interactive=False, verbosity=1, stdout=self.stdout)
        call_command("createcachetable", verbosity=0)
        self.signing_key()
        call_command("import_reserved_names", stdout=self.stdout)
        try:
            for line in declared.sync():
                self.say(line)
        except ValidationError as e:
            raise CommandError("An app declared in docker/.env (ARGONAUTH_CLIENT_*) was refused: " + "; ".join(e.messages))
        try:
            for line in first_admin.ensure():
                self.say(line)
        except Refused as e:
            raise CommandError(f"The first admin named in docker/.env (ARGONAUTH_ADMIN_*) was not made: {e}")

    def signing_key(self):
        path = settings.SIGNING_KEY_FILE
        if path.is_file() and path.stat().st_size:
            return
        if User.objects.exists() and not settings.LOCAL:
            raise CommandError(
                f"There is no token signing key at {path} (docker/secrets on the host), and this database "
                "already has accounts: the secrets folder has been emptied or mislaid. Put the key back from "
                "your copy of the folder. If the key is truly gone, make a new one on purpose: "
                "docker compose run --rm argonauth python manage.py generate_signing_key"
            )
        call_command("generate_signing_key", "--if-missing", stdout=self.stdout)
