import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from oidc.keys import new_signing_key_pem


class Command(BaseCommand):
    help = "Create the key that signs login tokens. Run once; never overwrites an existing key."

    def add_arguments(self, parser):
        parser.add_argument(
            "--if-missing", action="store_true", help="Succeed quietly when the key already exists"
        )

    def handle(self, *args, **options):
        path = settings.SIGNING_KEY_FILE
        if path.exists():
            if options["if_missing"]:
                return
            raise CommandError(f"{path} already exists. Replacing it would break every app's logins; not done.")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        except OSError as e:
            raise CommandError(
                f"Cannot create {path}: {e}. The secrets folder must exist and be writable by this container's user."
            )
        with os.fdopen(fd, "w") as f:
            f.write(new_signing_key_pem())
        self.stdout.write(f"Created {path}. Back it up somewhere that is not this machine.")
