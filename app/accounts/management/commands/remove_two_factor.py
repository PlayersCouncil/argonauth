"""Remove two-factor sign-in from an account, from the droplet.

    docker exec -it argonauth python manage.py remove_two_factor <account ID, username or email> --reason "..."

It shows the account it found and asks for the username before doing anything
(--yes skips the question).

For when it cannot be done in the admin: above all when every admin is locked
out of their own two-factor. Otherwise use the account's page in the admin.
The person is emailed, and it is recorded in the account log.
"""
from django.core.management.base import BaseCommand, CommandError

from accounts import two_factor
from accounts.lookup import accounts_matching


class Command(BaseCommand):
    help = "Remove two-factor sign-in from one account (with a reason; the person is emailed)"

    def add_arguments(self, parser):
        parser.add_argument("who", help="Account ID, username or email address")
        parser.add_argument("--reason", required=True, help="Why; kept in the account log")
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")

    def handle(self, *args, **options):
        who, reason = options["who"], options["reason"].strip()
        if not reason:
            raise CommandError("A reason is required.")
        users = accounts_matching(who)
        if len(users) != 1:
            raise CommandError(f"{len(users)} accounts match {who!r}; need exactly one. Use the account ID.")
        user = users[0]
        self.stdout.write(f"Account  {user.pk}")
        self.stdout.write(f"Username {user.username}   Display name {user.display_name}")
        self.stdout.write("Emails   " + (", ".join(user.emailaddress_set.values_list("email", flat=True)) or "-"))
        if not options["yes"]:
            if input("Remove this account's two-factor sign-in? Type the username to confirm: ") != user.username:
                raise CommandError("Not confirmed; nothing changed.")
        if not two_factor.remove(user, "command line", reason):
            raise CommandError(f"{user.username} has no two-factor sign-in to remove.")
        self.stdout.write(f"Removed two-factor sign-in from {user.username} ({user.pk}). They have been emailed.")
