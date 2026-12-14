"""Every mail the site sends goes through here, and none is sent while a page waits.

Why (W-04). The mail relay is on the internet: each send is a conversation of several round
trips (STARTTLS, AUTH, the message), a few hundred milliseconds. Sent inside the request, it
made the answer that slow whenever a mail went, and no slower when none did. Some mails go
for one kind of address and not for another (the "no account uses this address" and "you
already have an account" mails stop after two a day per address), so how long Forgot
Password or Register took told a stranger whether an address had an account. The pages
themselves were already the same byte for byte.

So, during a request, a mail is written (rendered, in the person's language) as before, but
not sent: it is kept until the response has gone, and then handed to one sender thread for
the process, through a queue of at most settings.MAIL_QUEUE_SIZE. What the page says is
decided before that, exactly as before: the day's allowance per network, the two-a-day cap
per recipient and the one-a-minute Send Again are all counted in the request.

What is not deferred:
- Anything sent outside a request (management commands, the scheduled jobs, the notices' own threads):
  sent at once, in place, so that a command has sent its mail before it exits, and a
  failure is raised to it as before.
- A backend that does its work in this process (memory, the console, a file): sent at once,
  in place. There is no conversation to wait on, and the tests read their outbox straight
  after a request (settings.MAIL_SENT_IN_PLACE).

The queue is in order of who wanted the mail: a person's own mail (a verification, a reset
link, a notice about their account) is sent before the two kinds a stranger can cause to
go to someone who never asked ("no account uses this address", "you already have an
account"), so that a burst of those cannot hold up anyone's sign-up (fifth pass N5-L2-01).

A send the relay refuses for now (a 4xx answer) or that cannot reach the relay is tried
again after a pause, settings.MAIL_RETRY_PAUSES (Ketura's Decision 17). One that still fails,
or is refused for good, is logged at ERROR with what it was (the subject, never the addresses
or the body), which reaches the admins as a failing page does (LOGGING, argonauth.errormail),
and is counted where the admins can see it without the relay: the admin's front page
(`failures`). The admins' own error mails go the same way, but a failure
of one is only logged at WARNING, on the console: a failing relay must not set off a mail
about the mail about the mail. Before this, the same failure inside a request was a server
error page for the person, and the same admin mail.

When the process stops (gunicorn's graceful stop on `docker compose stop`), what is still
queued is sent first, for at most settings.MAIL_DRAIN_SECONDS; whatever is left after that
is logged as not sent. gunicorn lets a stopping worker finish its requests first, and each
request hands over its mail as it finishes, so a mail is in the queue by then.
"""
import atexit
import itertools
import logging
import queue
import smtplib
import threading
import time

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.core.signals import request_finished

log = logging.getLogger(__name__)

_local = threading.local()
_queue = None
_worker = None
_start_lock = threading.Lock()
_order = itertools.count()  # first in, first out among mails of the same kind

# The queue's order: lower goes first
OWN, ADMINS, STRANGERS = 0, 1, 2

FAILURES_KEY = "argonauth:mail-failures"
FAILURES_KEPT = 50  # the most recent sends that failed for good, for the admin's front page
FAILURES_FOR = 30 * 24 * 60 * 60


def _class_path(connection):
    kind = type(connection)
    return f"{kind.__module__}.{kind.__qualname__}"


def _in_request():
    from allauth.core import context

    return getattr(context, "request", None) is not None


def send(message, fail_silently=False, admins=False, caused_by_a_stranger=False):
    """Send `message` (an EmailMessage, fully written): after the response if this is a
    request, at once otherwise. Returns what Django's send() returns, or 1 when handed on.
    `caused_by_a_stranger`: a mail to someone who never asked for it (the queue sends it last)."""
    if not message.recipients():
        return 0
    if message.connection is not None:
        connection = message.connection
    else:
        connection = get_connection(fail_silently=fail_silently)
    if _class_path(connection) in settings.MAIL_SENT_IN_PLACE or not _in_request():
        return connection.send_messages([message]) or 0
    if fail_silently:
        # The thread reports a failure itself; a backend told to be silent would hide it
        connection = get_connection(fail_silently=False)
    pending = getattr(_local, "pending", None)
    if pending is None:
        pending = _local.pending = []
    message.argonauth_caused_by_a_stranger = caused_by_a_stranger
    kind = ADMINS if admins else STRANGERS if caused_by_a_stranger else OWN
    pending.append((kind, next(_order), (connection, message, admins, 0)))
    return 1


def send_mail(subject, message, from_email, recipient_list, fail_silently=False, html_message=None):
    """django.core.mail.send_mail, through `send`."""
    mail = EmailMultiAlternatives(subject, message, from_email, recipient_list)
    if html_message:
        mail.attach_alternative(html_message, "text/html")
    return send(mail, fail_silently=fail_silently)


def mail_admins(subject, message, fail_silently=False, html_message=None):
    """django.core.mail.mail_admins, through `send`; a failure of one is never mailed about."""
    if not settings.ADMINS:
        return 0
    mail = EmailMultiAlternatives(
        f"{settings.EMAIL_SUBJECT_PREFIX}{subject}", message, settings.SERVER_EMAIL, [a[1] for a in settings.ADMINS]
    )
    if html_message:
        mail.attach_alternative(html_message, "text/html")
    return send(mail, fail_silently=fail_silently, admins=True)


def _after_response(sender, **kwargs):
    pending = getattr(_local, "pending", None)
    if not pending:
        return
    _local.pending = []
    for item in pending:
        _hand_over(item)


request_finished.connect(_after_response, dispatch_uid="argonauth.mailout")


def _hand_over(entry):
    _start()
    try:
        _queue.put_nowait(entry)
    except queue.Full:
        # Hundreds already waiting: the relay is down or very slow, and the admins have been
        # told. Sent here rather than lost (this request's thread waits on it, as before W-04).
        log.warning("The mail queue is full; sending in place")
        connection, message, admins, _attempt = entry[-1]
        _deliver((connection, message, admins, None))  # once: a request must not wait out the pauses


def _start():
    global _queue, _worker
    if _worker is not None and _worker.is_alive():
        return
    with _start_lock:
        if _queue is None:
            _queue = queue.PriorityQueue(maxsize=settings.MAIL_QUEUE_SIZE)
        if _worker is None or not _worker.is_alive():
            # Started on first use, so in the gunicorn worker (after the fork), not the master
            _worker = threading.Thread(target=_run, name="send-mail", daemon=True)
            _worker.start()


def _run():
    while True:
        entry = _queue.get()
        try:
            _deliver(entry[-1])
        finally:
            _queue.task_done()


def _for_now(error):
    """Is this a failure worth trying again: the relay unreachable, or refusing for now (4xx)?"""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        return bool(error.recipients) and all(400 <= code < 500 for code, _ in error.recipients.values())
    if isinstance(error, smtplib.SMTPResponseException):
        return 400 <= error.smtp_code < 500
    return isinstance(error, (smtplib.SMTPServerDisconnected, OSError))


_retrying = 0  # mails waiting out a pause before they are tried again
_retrying_lock = threading.Lock()


def _try_again_later(pause, entry):
    """Put a mail back in the queue after `pause` seconds, without holding up the queue."""
    global _retrying

    def back():
        global _retrying
        try:
            _hand_over(entry)
        finally:
            with _retrying_lock:
                _retrying -= 1

    with _retrying_lock:
        _retrying += 1
    timer = threading.Timer(pause, back)
    timer.daemon = True
    timer.start()


def _deliver(item):
    """Send one mail. `item` is (connection, message, admins, attempt): `attempt` counts the
    tries made so far, or is None for a mail to be tried once only."""
    connection, message, admins, *rest = item
    attempt = rest[0] if rest else 0
    # An admins' error mail is tried once: about a failure, and a relay that is down is the likeliest
    pauses = () if admins or attempt is None else tuple(settings.MAIL_RETRY_PAUSES)
    attempt = attempt or 0
    try:
        connection.send_messages([message])
    except Exception as error:  # noqa: BLE001  (a thread has nobody to raise to: logged, and so reported)
        if attempt < len(pauses) and _for_now(error):
            log.info("A mail was refused for now (%s); trying again in %ss", type(error).__name__, pauses[attempt])
            kind = STRANGERS if getattr(message, "argonauth_caused_by_a_stranger", False) else OWN
            _try_again_later(pauses[attempt], (kind, next(_order), (connection, message, admins, attempt + 1)))
        elif admins:
            log.warning("An error mail to the admins was not sent: %s", message.subject, exc_info=True)
        else:
            _count_failure(message.subject)
            log.error("A mail was not sent: %s", message.subject, exc_info=True)
    finally:
        if threading.current_thread() is _worker:
            # The report of a failure may have used the database (argonauth.errormail)
            from django.db import connections

            connections.close_all()


def _count_failure(subject):
    """Noted in the shared cache (the database), which the admin's front page reads: a failing
    relay cannot be relied on to tell anyone about itself."""
    from django.core.cache import cache
    from django.utils import timezone

    try:
        kept = cache.get(FAILURES_KEY) or []
        kept = ([(timezone.now().isoformat(timespec="seconds"), str(subject))] + kept)[:FAILURES_KEPT]
        cache.set(FAILURES_KEY, kept, FAILURES_FOR)
    except Exception:  # noqa: BLE001  (the database may be what is failing; the log has the mail all the same)
        log.warning("A failed mail could not be counted", exc_info=True)


def failures():
    """The sends that failed for good lately, newest first: [(ISO time, subject)]."""
    from django.core.cache import cache

    return cache.get(FAILURES_KEY) or []


def wait_until_sent(timeout=None):
    """Block until everything handed on so far has been sent (or failed); True if it all
    was within `timeout` seconds. For the end of the process, and for tests."""
    if _queue is None:
        return True
    deadline = None if timeout is None else time.monotonic() + timeout
    while _queue.unfinished_tasks or _retrying:
        if deadline is not None and time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
    return True


@atexit.register
def _drain():
    if _queue is None or _worker is None or not _worker.is_alive():
        return
    if not wait_until_sent(settings.MAIL_DRAIN_SECONDS):
        log.error("%d mail(s) were not sent: the process stopped first", _queue.unfinished_tasks + _retrying)
