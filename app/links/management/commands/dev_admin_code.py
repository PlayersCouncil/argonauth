"""Print the current two-factor code for the seeded dev admin (local only)."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from allauth.mfa.totp.internal import auth as totp

from .seed_dev import DEV_ADMIN_TOTP_SECRET


class Command(BaseCommand):
    help = "Print the current two-factor code for the seeded 'admin' account (local mode only)"

    def handle(self, *args, **options):
        if not settings.LOCAL:
            raise CommandError("dev_admin_code is for local development.")
        counter = next(totp.yield_hotp_counters_from_time())
        self.stdout.write(totp.format_hotp_value(totp.hotp_value(DEV_ADMIN_TOTP_SECRET, counter)))
