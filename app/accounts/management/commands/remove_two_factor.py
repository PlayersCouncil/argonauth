"""Remove two-factor sign-in from an account, from the droplet.

    docker exec -it argonauth python manage.py remove_two_factor <account ID, username or email> --reason "..."

For when it cannot be done in the admin: above all when every admin is locked
out of their own two-factor. Otherwise use the account's page in the admin.
The person is emailed, and it is recorded in the account log.
"""
import uuid

from django.core.management.base import BaseCommand, CommandError

from accounts import two_factor
from accounts.models import User


class Command(BaseCommand):
    help = "Remove two-factor sign-in from one account (with a reason; the person is emailed)"

    def add_arguments(self, parser):
        parser.add_argument("who", help="Account ID, username or email address")
        parser.add_argument("--reason", required=True, help="Why; kept in the account log")

    def handle(self, *args, **options):
        who, reason = options["who"], options["reason"].strip()
        if not reason:
            raise CommandError("A reason is required.")
        try:
            matches = User.objects.filter(pk=uuid.UUID(who))
        except ValueError:
            matches = User.objects.filter(username__iexact=who) | User.objects.filter(emailaddress__email__iexact=who)
        users = list(matches.distinct())
        if len(users) != 1:
            raise CommandError(f"{len(users)} accounts match {who!r}; need exactly one. Use the account ID.")
        user = users[0]
        if not two_factor.remove(user, "command line", reason):
            raise CommandError(f"{user.username} has no two-factor sign-in to remove.")
        self.stdout.write(f"Removed two-factor sign-in from {user.username} ({user.pk}). They have been emailed.")
