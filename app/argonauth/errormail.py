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

What a mail says is built here from a short list of things known to be safe (`report`),
not by Django's report with its secrets blanked. Django's blanking of the form depends on
the view having marked its fields sensitive, which has not happened when the failure is
before the view (a database blip in a middleware) or on a view nobody marked: then the
typed password, or an app's client secret, went to the admins in clear (audit Q-12). So
a mail never carries a value from the form, the cookies, the headers or the query string,
nor the path as typed (a reset or confirmation link is a secret), nor the traceback's
local variables.
"""
import logging
import threading
import time
import traceback

from django.conf import settings
from django.urls import resolve
from django.utils.functional import empty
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


class QuietClientErrors(logging.Filter):
    """For the console: a refusal of the visitor's request (a 4xx) is one line, without the
    traceback of the exception that refused it. A stranger can send thousands of malformed
    bodies, and each traceback is forty lines pushing real ones out of the rotated logs."""

    def filter(self, record):
        status = getattr(record, "status_code", None)
        if status is not None and 400 <= status < 500 and record.exc_info:
            record = logging.makeLogRecord({**record.__dict__, "exc_info": None, "exc_text": None})
        return record


class WithoutSecretLinks(logging.Filter):
    """For the console: Django names the path of a refused or failed request in its log line
    ("Forbidden (CSRF cookie not set.): /accounts/password/reset/key/..."), and a reset or
    confirmation link's path is itself the secret. Blanked here as gunicorn's access log
    blanks it (argonauth/gunicorn_conf.py)."""

    def filter(self, record):
        from argonauth.gunicorn_conf import without_secrets

        if isinstance(record.args, tuple) and record.args:
            args = tuple(without_secrets(a) if isinstance(a, str) else a for a in record.args)
            if args != record.args:
                record = logging.makeLogRecord({**record.__dict__, "args": args})
        return record


def is_mailed(record):
    status = getattr(record, "status_code", None)
    return status is None or status >= 500


def _url_pattern(request):
    """The page's URL pattern ("accounts/password/reset/key/<uidb36>-<key>/"), never the path
    as typed. Found again if the failure came before Django had looked it up."""
    match = getattr(request, "resolver_match", None)
    if match is None:
        try:
            match = resolve(request.path_info)
        except Exception:  # noqa: BLE001  (Resolver404, or anything: a report must not fail for this)
            return "(no page)"
    return match.route or match.view_name or "(no page)"


def _user_id(request):
    """The signed-in account's ID if it is already known, without asking the database
    (which may be the thing that failed)."""
    user = request.__dict__.get("user")
    wrapped = getattr(user, "_wrapped", user)
    if wrapped is not None and wrapped is not empty and getattr(wrapped, "is_authenticated", False) is True:
        return str(wrapped.pk)
    cached = getattr(getattr(request, "session", None), "_session_cache", None)
    if isinstance(cached, dict) and cached.get("_auth_user_id"):
        return str(cached["_auth_user_id"])
    return "-"


def _form_field_names(request):
    """The names of the fields posted, never their values. Read only if the form was read
    already: reading it here could fail the same way the request did."""
    if request.method != "POST" or "_post" not in request.__dict__:
        return "-"
    names = sorted(set(request._post.keys()))
    shown = ", ".join(name[:40] for name in names[:30])
    return (shown + (f", and {len(names) - 30} more" if len(names) > 30 else "")) or "(none)"


def report(record):
    """(subject, body) of the mail for `record`, from the allowlist above only."""
    request = getattr(record, "request", None)
    exc_type, exc, tb = record.exc_info if record.exc_info else (None, None, None)
    if request is not None:
        pattern = _url_pattern(request)
        # Django logs a failed request as "%s: %s" % (reason, path): the reason only
        what = str(record.args[0]) if record.msg == "%s: %s" and record.args else "Failure"
        subject = f"{record.levelname}: {what} on {pattern}"
        lines = [
            f"Status:          {getattr(record, 'status_code', '-')}",
            f"Method:          {request.method}",
            f"URL pattern:     {pattern}",
            f"Account ID:      {_user_id(request)}",
            f"Form fields:     {_form_field_names(request)} (names only; values are never mailed)",
        ]
    else:
        subject = f"{record.levelname}: {record.getMessage()}"
        lines = [f"Logged by:       {record.name}", f"Message:         {record.getMessage()}"]
    if exc_type is not None:
        # The exceptions (with any they were raised from) and the code's lines, never the
        # values of local variables
        lines += ["", "Traceback (without local variables):",
                  "".join(traceback.format_exception(exc_type, exc, tb)).rstrip()]
    # One line, as a mail header must be
    subject = subject.replace("\n", "\\n").replace("\r", "\\r")[:200]
    return subject, "\n".join(lines)


class ThrottledAdminEmailHandler(AdminEmailHandler):
    def emit(self, record):
        if not settings.ADMINS or not is_mailed(record):
            return
        send, suppressed = decide(kind_of(record))
        if not send:
            return
        _local.suppressed = suppressed
        try:
            subject, body = report(record)
            self.send_mail(subject, body, fail_silently=True)
        finally:
            _local.suppressed = 0

    def send_mail(self, subject, message, *args, **kwargs):
        minutes = max(1, settings.ERROR_MAIL_INTERVAL // 60)
        note = f"At most one mail is sent for each kind of failure every {minutes} minute(s)."
        suppressed = getattr(_local, "suppressed", 0)
        if suppressed:
            note = f"{suppressed} more failure(s) of this kind happened since the last mail about it, and were not mailed. " + note
            subject = f"{subject} (+{suppressed} not mailed)"
        # Django's own handler, through the site's one sender: after the page has answered,
        # and a failure of this mail is never itself mailed about (argonauth/mailout.py)
        from argonauth import mailout

        mailout.mail_admins(subject, f"{note}\n\n{message}", *args, **kwargs)

