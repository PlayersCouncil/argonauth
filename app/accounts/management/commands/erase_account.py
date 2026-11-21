"""An admin's answer to "please remove my data" (see the privacy page).

    manage.py erase_account <account ID, username or email>

There is no self-service deletion, by Ketura's decision of 2026-11-20.
"""
import uuid

from django.core.management.base import BaseCommand, CommandError

from accounts.erasure import erase
from accounts.models import User


class Command(BaseCommand):
    help = "Remove an account's personal data, keeping a disabled shell with its ID and links"

    def add_arguments(self, parser):
        parser.add_argument("who", help="Account ID, username or email address")
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")

    def handle(self, *args, **options):
        who = options["who"]
        try:
            matches = User.objects.filter(pk=uuid.UUID(who))
        except ValueError:
            matches = User.objects.filter(username__iexact=who) | User.objects.filter(
                emailaddress__email__iexact=who
            )
        users = list(matches.distinct())
        if len(users) != 1:
            raise CommandError(f"{len(users)} accounts match {who!r}; need exactly one. Use the account ID.")
        user = users[0]
        if user.erased_at:
            raise CommandError("That account was already erased.")

        links = list(user.links.values_list("system", "external_name"))
        self.stdout.write(f"Account  {user.pk}")
        self.stdout.write(f"Username {user.username}   Display name {user.display_name}")
        self.stdout.write("Emails   " + (", ".join(user.emailaddress_set.values_list("email", flat=True)) or "-"))
        self.stdout.write("Links    " + (", ".join(f"{s}:{n}" for s, n in links) or "-") + "   (kept)")
        if not options["yes"]:
            if input("Erase this account's personal data? This cannot be undone. Type the username to confirm: ") != user.username:
                raise CommandError("Not confirmed; nothing changed.")
        erase(user)
        self.stdout.write(f"Erased. {user.pk} remains as a disabled shell with {len(links)} link(s).")
