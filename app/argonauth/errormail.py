"""Mail to the admins about failing pages, without letting a stranger fill their mailbox.

Django mails every admin (ARGONAUTH_ERROR_EMAILS) on every server error and on some
refusals of a bad request. Anyone who can make one such response can make thousands, and
each one was a mail: 286 in 15 seconds from one address through nginx (audit S-07). That
fills the mailbox and spends the mail relay's quota and the sender's reputation, which
the verification mails depend on. So, here:

- nothing is mailed for a response in the 4xx range: those are the visitor's doing, and
  the log has them;
- of each kind of failure (where it was logged, the status, the exception, and the page's
  URL pattern: never the path as typed, which a stranger can vary at will), one mail per
  ERROR_MAIL_INTERVAL seconds; and of all kinds together, ERROR_MAIL_MAX_PER_INTERVAL;
- the next mail of a kind says how many like it were not sent in between.

Counting uses the limiter's table (argonauth/ratelimit.py), so the four threads and any
restart share one count. If the database is what is failing, counting falls back to a
count in this process, so that a database outage is one mail, not one per request.
"""
import threading
import time

from django.conf import settings
from django.utils.log import AdminEmailHandler

from argonauth import ratelimit

_SUPPRESSED_KEPT = 30 * 24 * 60 * 60
_local = threading.local()
_memory_lock = threading.Lock()
_memory = {}  # kind -> [window started, suppressed since the last mail]


def kind_of(record):
    request = getattr(record, "request", None)
    match = getattr(request, "resolver_match", None) if request is not None else None
    page = (match.route or match.view_name) if match is not None else "(no page)"
    exc = record.exc_info[0] if record.exc_info and record.exc_info[0] else None
    exc_name = f"{exc.__module__}.{exc.__qualname__}" if exc else "-"
    return "|".join([record.name, str(getattr(record, "status_code", "-")), exc_name, page, str(record.msg)[:200]])


def _decide_in_database(kind):
    interval = settings.ERROR_MAIL_INTERVAL
    if not ratelimit.allow("error-mail-kind", kind, 1, interval) or not ratelimit.allow(
        "error-mail-all", "", settings.ERROR_MAIL_MAX_PER_INTERVAL, interval
    ):
        ratelimit.allow("error-mail-suppressed", kind, 10**9, _SUPPRESSED_KEPT)
        return False, 0
    suppressed = ratelimit.used("error-mail-suppressed", kind)
    ratelimit.clear("error-mail-suppressed", kind)
    return True, suppressed


def _decide_in_memory(kind):
    now = time.monotonic()
    with _memory_lock:
        started, suppressed = _memory.get(kind, (None, 0))
        if started is not None and now - started < settings.ERROR_MAIL_INTERVAL:
            _memory[kind] = (started, suppressed + 1)
            return False, 0
        _memory[kind] = (now, 0)
        return True, suppressed


def decide(kind):
    """(send it?, how many of this kind were not sent since the last one that was)."""
    try:
        return _decide_in_database(kind)
    except Exception:  # noqa: BLE001  (the database may be the very thing failing)
        return _decide_in_memory(kind)


def is_mailed(record):
    status = getattr(record, "status_code", None)
    return status is None or status >= 500


class ThrottledAdminEmailHandler(AdminEmailHandler):
    def emit(self, record):
        if not settings.ADMINS or not is_mailed(record):
            return
        send, suppressed = decide(kind_of(record))
        if not send:
            return
        _local.suppressed = suppressed
        try:
            super().emit(record)
        finally:
            _local.suppressed = 0

    def send_mail(self, subject, message, *args, **kwargs):
        minutes = max(1, settings.ERROR_MAIL_INTERVAL // 60)
        note = f"At most one mail is sent for each kind of failure every {minutes} minute(s)."
        suppressed = getattr(_local, "suppressed", 0)
        if suppressed:
            note = f"{suppressed} more failure(s) of this kind happened since the last mail about it, and were not mailed. " + note
            subject = f"{subject} (+{suppressed} not mailed)"
        super().send_mail(subject, f"{note}\n\n{message}", *args, **kwargs)

