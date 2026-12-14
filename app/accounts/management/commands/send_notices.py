"""Make the calls to the Council's other sites that are due (accounts/notices.py).

A change to an account is told to the other sites as it happens; this is for the calls
that did not get through then. Run every five minutes by the jobs container (app/jobs.py). Only
one sender runs at a time: if another is at work (a web process's, or an earlier run that
has not finished), this run leaves it to that one and says so.

    manage.py send_notices --tell-again

is for after a restore, when the sites may have been told of changes the restored database
no longer has. It tells each site again about every account that has signed in to it, as
the account is now: its claims and its links, or, for one that is switched off, that it is
switched off and signed out. Accounts erased since the dump are told as `restore.sh`'s
erasures are made again. And every `erased` a site never took (it was down for over a week)
is sent again: an erased person never signs in there again, so nothing else would."""
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts import notices
from accounts.models import AppNotice


def _as_it_is_now(user):
    if user.erased_at:
        return []
    if not user.is_active:
        return [notices.DISABLED, notices.SIGNED_OUT]
    return [notices.ACCOUNT, notices.LINKS]


class Command(BaseCommand):
    help = "Tell the other sites of account changes they have not yet been told of"

    def add_arguments(self, parser):
        parser.add_argument(
            "--tell-again", action="store_true",
            help="First tell every site again about every account that has signed in to it, as it is now (after a restore)",
        )

    def handle(self, *args, **options):
        if options["tell_again"]:
            with transaction.atomic():
                accounts = notices.note_everyone(_as_it_is_now)
                erased = notices.again_erased()
            self.stdout.write(f"send_notices: {accounts} account(s) to be told again, and {erased} erasure(s) a site never took")
        result = notices.deliver(wait=options["tell_again"])
        if result is None:
            self.stdout.write("send_notices: another sender is at work; it sends what is due")
            return
        sent, waiting = result
        unfinished = AppNotice.objects.filter(done__isnull=True).count()
        if sent or waiting or unfinished:
            self.stdout.write(f"send_notices: {sent} finished, {unfinished} still to send")
