"""Daily tidying, run by the jobs container (app/jobs.py). Nothing here changes
what anyone can do; it removes rows that have already stopped meaning anything."""
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from allauth.idp.oidc.models import Token

from accounts.models import AccountEvent, AppNotice, ReservedName
from argonauth import ratelimit

# The Link API log keeps every link made, refused or removed for good. What it also
# holds, and what makes it grow, are look-ups (one each time someone enters Gemp) and
# calls that failed to authenticate; those are kept this long.
LINK_LOG_NOISE_KEPT = timedelta(days=90)

# Lines of an account's log that record what an admin did to the account, kept for as long
# as the account (the rest go after ACCOUNT_LOG_KEPT, a setting). An admin action's kind
# ends in "_by_admin"; enabling, disabling and renaming are only ever done by an admin.
ADMIN_ACTION_KINDS = ("enabled", "disabled", "username_changed", "username_request_approved")


# What the other sites were told of an account's changes (accounts/notices.py), once told
NOTICES_KEPT = timedelta(days=30)

ADMIN_ACTIONS = Q(kind__endswith="_by_admin") | Q(kind__in=ADMIN_ACTION_KINDS)


def prune(rows, older_than, field="at"):
    """Delete the rows (a queryset) from before `older_than` ago; returns how many went."""
    return rows.filter(**{f"{field}__lt": timezone.now() - older_than}).delete()[0]


class Command(BaseCommand):
    help = (
        "Delete expired sessions, app tokens, rate-limit state and username holds, old Link API look-ups, "
        "old account-log lines, long-unused recognised browsers and finished notices to the other sites"
    )

    def handle(self, *args, **options):
        call_command("clearsessions")
        tokens, _ = Token.objects.filter(expires_at__lt=timezone.now()).delete()
        holds, _ = ReservedName.objects.filter(source=ReservedName.HELD, expires_at__lt=timezone.now()).delete()
        counters = ratelimit.delete_expired()
        from accounts import recognised

        browsers = recognised.prune()
        cached = cache.delete_expired() if hasattr(cache, "delete_expired") else 0
        from links.models import LinkEvent

        noise = prune(LinkEvent.objects.filter(action__in=("auth", "lookup")), LINK_LOG_NOISE_KEPT)
        account_log = prune(AccountEvent.objects.exclude(ADMIN_ACTIONS), settings.ACCOUNT_LOG_KEPT)
        # Except an `erased` a site never took: `send_notices --tell-again` sends it again once
        # the site is back, and that row is the only record of which site still has the person
        notices = prune(
            AppNotice.objects.filter(done__isnull=False).exclude(kind="erased", outcome__startswith="given up"),
            NOTICES_KEPT, field="done",
        )
        self.stdout.write(
            f"housekeeping: expired sessions cleared; {tokens} expired token(s), {holds} lapsed name hold(s), "
            f"{counters + cached} expired limit row(s), {noise} old Link API look-up(s), "
            f"{account_log} old account-log line(s), {browsers} recognised browser(s) unused for a year, "
            f"{notices} finished notice(s) to the other sites deleted"
        )
