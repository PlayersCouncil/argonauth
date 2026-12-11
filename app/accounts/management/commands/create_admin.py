"""Create a staff account that can actually sign in.

    docker exec -it argonauth python manage.py create_admin <username> <email>

It asks for the password, with the same rules as everyone else's. The new admin must then
switch on two-factor sign-in before the admin will open for them. The first admin of an
installation needs no command: docker/.env names it (accounts/first_admin.py).
"""
import getpass

from django.core.management.base import BaseCommand, CommandError

from accounts.admins import Refused, create_admin


class Command(BaseCommand):
    help = "Create a staff account with a verified email address"

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("email")
        parser.add_argument("--display-name")
        parser.add_argument("--password", help="For scripts and tests. Without it, you are asked.")

    def handle(self, *args, **options):
        password = options["password"]
        if password is None:
            password = getpass.getpass("Password: ")
            if getpass.getpass("Password (again): ") != password:
                raise CommandError("The two did not match.")
        try:
            user = create_admin(options["username"], options["email"], password=password, display_name=options["display_name"])
        except Refused as e:
            raise CommandError(str(e))
        self.stdout.write(
            f"Created admin '{user.username}'. Sign in, then switch on Two-Factor Authentication: "
            "the admin stays closed to this account until that is done."
        )
