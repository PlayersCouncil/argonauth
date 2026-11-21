"""Daily tidying, run by host cron (deploy/README.md). Nothing here changes
what anyone can do; it removes rows that have already stopped meaning anything."""
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from allauth.idp.oidc.models import Token

from accounts.models import ReservedName


class Command(BaseCommand):
    help = "Delete expired sessions, expired app tokens and lapsed username holds"

    def handle(self, *args, **options):
        call_command("clearsessions")
        tokens, _ = Token.objects.filter(expires_at__lt=timezone.now()).delete()
        holds, _ = ReservedName.objects.filter(source=ReservedName.HELD, expires_at__lt=timezone.now()).delete()
        self.stdout.write(f"housekeeping: expired sessions cleared; {tokens} expired token(s), {holds} lapsed name hold(s) deleted")
