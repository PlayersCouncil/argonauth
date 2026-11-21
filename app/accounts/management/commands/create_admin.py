"""Create a staff account that can actually sign in.

    docker exec -it argonauth python manage.py create_admin <username> <email>

Django's own `createsuperuser` makes the account without the verified email
address that sign-in requires. This makes both, and asks for the password
with the same rules as everyone else's. The new admin must then switch on
two-factor sign-in before the admin will open for them.
"""
import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from allauth.account.models import EmailAddress

from accounts.models import User
from accounts.reserved import check_username_available
from accounts.validators import username_charset


class Command(BaseCommand):
    help = "Create a staff account with a verified email address"

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("email")
        parser.add_argument("--display-name")
        parser.add_argument("--password", help="For scripts and tests. Without it, you are asked.")

    def handle(self, *args, **options):
        username, email = options["username"], options["email"].strip().lower()
        try:
            username_charset(username)
            check_username_available(username)
        except ValidationError as e:
            raise CommandError("; ".join(e.messages))
        if EmailAddress.objects.filter(email__iexact=email, verified=True).exists():
            raise CommandError(f"{email} already belongs to an account.")

        password = options["password"]
        if password is None:
            password = getpass.getpass("Password: ")
            if getpass.getpass("Password (again): ") != password:
                raise CommandError("The two did not match.")
        user = User(username=username, email=email, display_name=options["display_name"] or username)
        try:
            validate_password(password, user)
        except ValidationError as e:
            raise CommandError("; ".join(e.messages))

        with transaction.atomic():
            user.is_staff = user.is_superuser = True
            user.set_password(password)
            user.save()
            EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
        self.stdout.write(
            f"Created admin '{username}'. Sign in, then switch on Two-Factor Authentication: "
            "the admin stays closed to this account until that is done."
        )
