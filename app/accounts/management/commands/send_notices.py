"""Make the calls to the Council's other sites that are due (accounts/notices.py).

A change to an account is told to the other sites as it happens; this is for the calls
that did not get through then. Run every few minutes by host cron (deploy/README.md)."""
from django.core.management.base import BaseCommand

from accounts import notices
from accounts.models import AppNotice


class Command(BaseCommand):
    help = "Tell the other sites of account changes they have not yet been told of"

    def handle(self, *args, **options):
        sent, waiting = notices.deliver()
        unfinished = AppNotice.objects.filter(done__isnull=True).count()
        if sent or waiting or unfinished:
            self.stdout.write(f"send_notices: {sent} finished, {unfinished} still to send")
