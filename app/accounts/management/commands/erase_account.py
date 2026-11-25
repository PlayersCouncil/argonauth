"""An admin's answer to "please remove my data" (see the privacy page).

    manage.py erase_account <account ID, username or email>
    manage.py erase_account --id <account ID>     (the ID only: what deploy/restore.sh prints)

There is no self-service deletion, by Ketura's decision of 2026-11-20.
"""
import uuid

from django.core.management.base import BaseCommand, CommandError

from accounts.erasure import erase
from accounts.lookup import accounts_matching


class Command(BaseCommand):
    help = "Remove an account's personal data, keeping a disabled shell with its ID and links"

    def add_arguments(self, parser):
        parser.add_argument("who", help="Account ID, username or email address")
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
        parser.add_argument(
            "--id", action="store_true",
            help="Match the account's ID only, never a username or address (for a list of IDs, such as a restore's)",
        )

    def handle(self, *args, **options):
        who = options["who"]
        if options["id"]:
            # A line of the erasure list that someone has altered must not reach a live account
            # whose username happens to look like an ID (audit N4-K3-07)
            try:
                uuid.UUID(who)
            except ValueError:
                raise CommandError(f"{who!r} is not an account ID; nothing changed.") from None
        users = accounts_matching(who)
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
