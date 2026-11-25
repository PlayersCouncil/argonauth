"""Telling the Council's other sites when an account changes.

A site that signs people in with a PC account keeps a session of its own, for months, and
often a copy of the person's name. Left to itself it would learn of a change here only at
that person's next sign-in. So this site calls each of them when something happens:

    POST <their address>/accounts/<sub>              the username, display name, email or language changed
    POST <their address>/accounts/<sub>/disabled     the account was switched off
    POST <their address>/accounts/<sub>/erased       the account was erased or deleted
    POST <their address>/accounts/<sub>/signed-out   an admin signed the account out of everything
    POST <their address>/accounts/<sub>/password     its password was changed or reset
    POST <their address>/accounts/<sub>/links        its links to old accounts changed

Each call carries `Authorization: Bearer <the secret shared with that site>`. The first has
the account's claims as JSON; the others have no body. docs/INTEGRATING.md, "What This Site
Tells You", is the contract a receiving site builds to.

How a call is made:

- What happened is written down first (AppNotice), in the same transaction as the change,
  one row for each site that has an address here (settings.NOTIFY_RECEIVERS). A change that
  is rolled back tells nobody; one that is kept cannot be forgotten.
- Once the change is committed the calls are made at once, from a thread of their own:
  no request waits on another site.
- A site that does not answer, or answers 5xx or 429, is tried again later (`send_notices`,
  from cron): after 1, 5 and 15 minutes, 1, 3, 6 and 12 hours, then twice a day for a week.
  Then it is given up and logged as an error; the site learns at the person's next sign-in.
- Any other answer ends it. 2xx is done. 404, 405 and 501 mean the site has not built that
  call (the last three are optional). Anything else in the 4xx is logged as an error, which
  mails the admins (a wrong secret, mostly), and is not retried: nothing sent again would
  be answered differently.
- For one account at one site the calls go in the order things happened, and a later one
  waits for an earlier one that is still being retried.
- Every call is safe to repeat, and says what is true when it is sent: the claims are read
  then, and "disabled" is not sent for an account that has since been switched on again.
"""
import logging
import threading
from datetime import timedelta

import requests
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

log = logging.getLogger(__name__)

ACCOUNT, DISABLED, ERASED, SIGNED_OUT, PASSWORD, LINKS = "account", "disabled", "erased", "signed-out", "password", "links"
RETRY_AFTER = [60, 300, 900, 3600, 3 * 3600, 6 * 3600, 12 * 3600]  # seconds; then every 12 hours
GIVE_UP_AFTER = timedelta(days=7)
TIMEOUT = 5  # seconds for one call
LEASE = 120  # seconds a notice is spoken for while its call is being made
NOT_BUILT = (404, 405, 501)


def note(user, kind):
    """Something happened to this account (a User, or the ID of one that is gone): each
    site that is told of such things will be. Call it inside the change's transaction."""
    from .models import AppNotice

    receivers = settings.NOTIFY_RECEIVERS
    if not receivers:
        return
    sub = str(getattr(user, "pk", user))
    AppNotice.objects.bulk_create([AppNotice(app=app, sub=sub, kind=kind) for app in receivers])
    transaction.on_commit(lambda: _soon(sub))


def _soon(sub):
    """Make the calls for this account now, without holding up the request that caused them."""
    def run():
        try:
            deliver(sub=sub)
        except Exception:  # a thread has nobody to report to but the log
            log.exception("Telling the other sites about %s failed", sub)
        finally:
            connection.close()

    threading.Thread(target=run, name="send-notices", daemon=True).start()


def deliver(sub=None):
    """Make every call that is due (for one account, or for all). Returns (sent, to try again)."""
    from .models import AppNotice

    due = AppNotice.objects.filter(done__isnull=True, next_try__lte=timezone.now())
    if sub is not None:
        due = due.filter(sub=sub)
    sent = waiting = 0
    for app, account in sorted(set(due.values_list("app", "sub"))):
        # Everything unfinished for this account at this site, oldest first: nothing is
        # sent past one that is still waiting its turn
        for notice in AppNotice.objects.filter(app=app, sub=account, done__isnull=True).order_by("pk"):
            if notice.next_try > timezone.now() or not _take(notice):
                waiting += 1
                break
            if _deliver(notice):
                sent += 1
            else:
                waiting += 1
                break
    return sent, waiting


def _take(notice):
    """Speak for this notice, so that the thread and the cron job never both send it."""
    from .models import AppNotice

    now = timezone.now()
    return AppNotice.objects.filter(pk=notice.pk, done__isnull=True, next_try__lte=now).update(
        next_try=now + timedelta(seconds=LEASE)
    ) == 1


def _deliver(notice):
    """One call. True when the notice is finished with (whatever the answer), False to try again."""
    receiver = settings.NOTIFY_RECEIVERS.get(notice.app)
    if receiver is None:
        return _done(notice, "no address for this site any more")
    path, body, skip = _what_to_send(notice)
    if skip:
        return _done(notice, skip)
    try:
        answer = requests.post(
            receiver["url"].rstrip("/") + path, json=body,
            headers={"Authorization": f"Bearer {receiver['secret']}", "User-Agent": "PC-Account"},
            timeout=TIMEOUT, allow_redirects=False,
        )
        status, problem = answer.status_code, None
    except requests.RequestException as e:
        status, problem = None, type(e).__name__
    if status is not None and 200 <= status < 300:
        return _done(notice, f"{status}")
    if status in NOT_BUILT:
        # Every site that is told anything takes the first three calls, so there this is a
        # wrong address. The others a site may leave unbuilt.
        log.log(
            logging.WARNING if notice.kind in (ACCOUNT, DISABLED, ERASED) else logging.INFO,
            "%s has nothing at %s (HTTP %s). Not sent again.", notice.app, path, status,
        )
        return _done(notice, f"{status}: {notice.app} does not take this call")
    if status is not None and 400 <= status < 500 and status != 429:
        log.error("%s refused to be told '%s' about %s: HTTP %s. Not sent again.", notice.app, notice.kind, notice.sub, status)
        return _done(notice, f"{status}: refused")
    return _later(notice, problem or f"{status}")


def _what_to_send(notice):
    """(path, JSON body or None, reason to send nothing or None). Read now, not when it was noted."""
    from allauth.idp.oidc.adapter import get_adapter

    from .models import User

    path = f"/accounts/{notice.sub}"
    if notice.kind == ERASED:
        return f"{path}/erased", None, None
    user = User.objects.filter(pk=notice.sub).first()
    if user is None or user.erased_at:
        return path, None, "the account is gone: 'erased' says it all"
    if notice.kind == DISABLED and user.is_active:
        return path, None, "switched on again before it was sent"
    if notice.kind != ACCOUNT:
        return f"{path}/{notice.kind}", None, None
    # The claims an app reads at sign-in (oidc/adapter.py), so the two can never differ
    claims = get_adapter().get_claims("userinfo", user, None, ("openid", "profile", "email"))
    return path, claims, None


def _done(notice, outcome):
    type(notice).objects.filter(pk=notice.pk).update(done=timezone.now(), outcome=outcome[:200])
    return True


def _later(notice, problem):
    now = timezone.now()
    if now - notice.made > GIVE_UP_AFTER:
        log.error(
            "%s could not be told '%s' about %s in a week (last: %s). Given up: it will learn at their next sign-in.",
            notice.app, notice.kind, notice.sub, problem,
        )
        return _done(notice, f"given up: {problem}")
    wait = RETRY_AFTER[min(notice.attempts, len(RETRY_AFTER) - 1)]
    type(notice).objects.filter(pk=notice.pk).update(
        attempts=notice.attempts + 1, next_try=now + timedelta(seconds=wait), outcome=str(problem)[:200]
    )
    log.warning("%s did not take '%s' about %s (%s): again in %s seconds", notice.app, notice.kind, notice.sub, problem, wait)
    return False


def connect():
    """A change to a link, however it is made (an app's report, the admin, a command)."""
    from django.db.models.signals import post_delete, post_save

    from links.models import Link

    def changed(sender, instance, **kwargs):
        note(instance.user_id, LINKS)

    post_save.connect(changed, sender=Link, weak=False, dispatch_uid="tell-links-saved")
    post_delete.connect(changed, sender=Link, weak=False, dispatch_uid="tell-links-deleted")
