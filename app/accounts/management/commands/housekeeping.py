"""Daily tidying, run by host cron (deploy/README.md). Nothing here changes
what anyone can do; it removes rows that have already stopped meaning anything."""
from datetime import timedelta

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from allauth.idp.oidc.models import Token

from accounts.models import ReservedName
from argonauth import ratelimit

# The Link API log keeps every link made, refused or removed for good. What it also
# holds, and what makes it grow, are look-ups (one each time someone enters Gemp) and
# calls that failed to authenticate; those are kept this long.
LINK_LOG_NOISE_KEPT = timedelta(days=90)


class Command(BaseCommand):
    help = "Delete expired sessions, app tokens, rate-limit state and username holds, and old Link API look-ups"

    def handle(self, *args, **options):
        call_command("clearsessions")
        tokens, _ = Token.objects.filter(expires_at__lt=timezone.now()).delete()
        holds, _ = ReservedName.objects.filter(source=ReservedName.HELD, expires_at__lt=timezone.now()).delete()
        counters = ratelimit.delete_expired()
        cached = cache.delete_expired() if hasattr(cache, "delete_expired") else 0
        from links.models import LinkEvent

        noise, _ = LinkEvent.objects.filter(
            action__in=("auth", "lookup"), at__lt=timezone.now() - LINK_LOG_NOISE_KEPT
        ).delete()
        self.stdout.write(
            f"housekeeping: expired sessions cleared; {tokens} expired token(s), {holds} lapsed name hold(s), "
            f"{counters + cached} expired limit row(s), {noise} old Link API look-up(s) deleted"
        )
