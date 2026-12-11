"""Delete accounts that never verified an email address (mellon-plan 01, "Bots").

An unverified account can do nothing; after a week it is clutter and a squat
on a username. Run daily by the jobs container (app/jobs.py).
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import User


class Command(BaseCommand):
    help = "Delete accounts older than --days that have no verified email address"

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7)
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=options["days"])
        stale = (
            User.objects.filter(date_joined__lt=cutoff, is_staff=False, erased_at__isnull=True)
            .exclude(emailaddress__verified=True)
            .exclude(links__isnull=False)
        )
        count = stale.count()
        if options["dry_run"]:
            self.stdout.write(f"prune_unverified: would delete {count} account(s) unverified for {options['days']}+ days")
            return
        stale.delete()
        self.stdout.write(f"prune_unverified: deleted {count} account(s) unverified for {options['days']}+ days")
