"""Telling the Council's other sites when an account changes.

A site that signs people in with a PC account keeps a session of its own, for months, and
often a copy of the person's name. Left to itself it would learn of a change here only at
that person's next sign-in. So this site calls each of them when something happens:

    POST <their address>/accounts/<sub>              the username, display name, email or language changed,
                                                     an address was confirmed, or the account was switched on again
    POST <their address>/accounts/<sub>/disabled     the account was switched off
    POST <their address>/accounts/<sub>/erased       the account was erased or deleted
    POST <their address>/accounts/<sub>/signed-out   the account was signed out of everything
    POST <their address>/accounts/<sub>/password     its password was changed or reset
    POST <their address>/accounts/<sub>/links        its links to old accounts changed

Each call carries `Authorization: Bearer <the secret shared with that site>`. The first has
the account's claims as JSON; the others have no body. docs/INTEGRATING.md, "What This Site
Tells You", is the contract a receiving site builds to.

Who is told (Ketura's Decision 11 on the fourth audit pass and its amendment;
`sites_to_tell`, the one place it is decided): a site hears about an account only once it
knows the account (KnownToSite), and never while the account has no confirmed address. A
site comes to know an account when a sign-in to one of its clients completes (the code is
redeemed), or when a link is made for the account in the system one of its clients speaks
for (ClientProfile.system: an admin's link to a GEMP account says there is a GEMP account).
The sign-in itself carries the claims, so it causes no call; the link's own `links` call is
sent. Nothing from before is sent later.

How a call is made:

- What happened is written down first (AppNotice), in the same transaction as the change,
  one row for each site to be told. A change that is rolled back tells nobody; one that is
  kept cannot be forgotten. A newer row of the same kind for the same account and site makes
  the older one moot (each call says what is true when it is sent), and `erased` makes
  everything else waiting for that account at that site moot.
- Once the change is committed this process's one sender is woken, without holding up the
  request: one thread, never one per change. Only one sender runs at a time on the machine
  (a lock on a file, which the system lets go of if its holder dies), whether it is a web
  process's or the `send_notices` job's. A management command waits for its sender before
  it exits, so its changes do not wait for the next scheduled run.
- Each site has a lane of its own: one call at a time to each, all sites at once, so one
  site's slowness never delays another's calls. At each site the calls that end sessions go
  first (erased, disabled, signed-out, then password, then claims and links), and none waits
  behind an unfinished call of another kind. A site that does not answer at all is left
  until the next run.
- A call takes at most TIMEOUT seconds in all, however slowly the other end answers. Only
  the status of the answer is read, never its body; nothing is unpacked.
- A site that does not answer, or answers 5xx or 429, is tried again later (`send_notices`,
  from the jobs container): after 1, 5 and 15 minutes, 1, 3, 6 and 12 hours, then twice a day for a week.
  Then it is given up and logged as an error; the site learns at the person's next sign-in.
- Any other answer ends it. 2xx is done. 404, 405 and 501 mean the site has not built that
  call (the last three are optional). A redirect is not followed. A redirect, or anything
  else in the 4xx, is logged as an error, which mails the admins (a wrong secret, mostly),
  and is not sent again: nothing sent again would be answered differently.
- Every call is safe to repeat, and says what is true when it is sent: the claims are read
  then, "disabled" is not sent for an account that has since been switched on again, and
  claims are not sent for one that is switched off (switching it on again sends them).
"""
import atexit
import fcntl
import functools
import hashlib
import json
import logging
import os
import queue
import selectors
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone

log = logging.getLogger(__name__)

ACCOUNT, DISABLED, ERASED, SIGNED_OUT, PASSWORD, LINKS = "account", "disabled", "erased", "signed-out", "password", "links"
# The order a site's waiting calls are made in: those that end sessions first
ORDER = (ERASED, DISABLED, SIGNED_OUT, PASSWORD, ACCOUNT, LINKS)
RETRY_AFTER = [60, 300, 900, 3600, 3 * 3600, 6 * 3600, 12 * 3600]  # seconds; then every 12 hours
GIVE_UP_AFTER = timedelta(days=7)
TIMEOUT = 10  # seconds one call may take in all: connecting, sending, and the first line of the answer
LEASE = 120  # seconds a notice is spoken for while its call is being made (more than TIMEOUT)
NOT_BUILT = (404, 405, 501)
MOST_READ = 16 * 1024  # bytes of an answer read at most, looking for its status line
LOCK_WAIT = 120  # seconds a sender waits for another to finish before leaving it to the next scheduled run
EXIT_WAIT = 60  # seconds a process that is ending waits for its sender


# --- Who is told -------------------------------------------------------------------------

def sites_to_tell(user):
    """The sites (keys of settings.NOTIFY_RECEIVERS) to be told about this account (a User,
    or its ID): those that know it (KnownToSite: it signed in to one of their clients, or
    was linked in a system one of them speaks for), and none while it has no confirmed
    address. The one place this is decided (Ketura's Decision 11 and its amendment)."""
    from allauth.account.models import EmailAddress

    from .models import KnownToSite

    receivers = settings.NOTIFY_RECEIVERS
    if not receivers or getattr(user, "erased_at", None):
        return []
    user_id = str(getattr(user, "pk", user))
    if not EmailAddress.objects.filter(user_id=user_id, verified=True).exists():
        return []
    known = set(KnownToSite.objects.filter(user_id=user_id, site__in=list(receivers)).values_list("site", flat=True))
    return [site for site in receivers if site in known]


def can_sign_in(user):
    """Can anyone sign in to this account at all: switched on, not erased, and with a
    confirmed address (a sign-up nobody has confirmed cannot). What the Link API's `active` says."""
    from allauth.account.models import EmailAddress

    return bool(
        user is not None and user.is_active and not user.erased_at
        and EmailAddress.objects.filter(user=user, verified=True).exists()
    )


def _known(user_id, sites, how):
    """`sites` know this account from now on, if they did not already."""
    from .models import KnownToSite

    now = timezone.now()
    for site in sites:
        if how == KnownToSite.SIGN_IN and KnownToSite.objects.filter(user_id=user_id, site=site).update(last_sign_in=now):
            continue
        if how == KnownToSite.LINK and KnownToSite.objects.filter(user_id=user_id, site=site).exists():
            continue
        try:
            with transaction.atomic():
                KnownToSite.objects.create(
                    user_id=user_id, site=site, how=how, first=now,
                    last_sign_in=now if how == KnownToSite.SIGN_IN else None,
                )
        except IntegrityError:  # two at once: the other one wrote it
            pass


def signed_in(user_id, client_id):
    """A sign-in to this app's client has completed (its code was redeemed): the app's site,
    if it is one, knows the account from now on. Nothing is sent for it: the site learns
    what it needs from the sign-in itself."""
    from links.models import ClientProfile

    from .models import KnownToSite

    site = ClientProfile.objects.filter(client_id=client_id).values_list("site", flat=True).first()
    if site:
        _known(user_id, [site], KnownToSite.SIGN_IN)


def known_through_link(link):
    """A link was made in `link.system`: the sites whose clients speak for that system know
    the account from now on (Ketura, 2026-11-25: such a link says there is an account
    there). Only the system a client asserts counts, never those it is shown."""
    from links.models import ClientProfile

    from .models import KnownToSite

    sites = set(
        ClientProfile.objects.filter(system=link.system).exclude(site="").values_list("site", flat=True)
    )
    _known(link.user_id, sorted(sites), KnownToSite.LINK)


def note(user, kind):
    """Something happened to this account (a User, or the ID of one): each site that is
    told about it will be. Call it inside the change's transaction, before anything the
    rule reads is removed (an erasure deletes the confirmed addresses)."""
    from .models import AppNotice

    sites = sites_to_tell(user)
    if not sites:
        return 0
    sub = str(getattr(user, "pk", user))
    waiting = AppNotice.objects.filter(app__in=sites, sub=sub, done__isnull=True)
    if kind != ERASED:
        waiting = waiting.filter(kind=kind)
    waiting.update(done=timezone.now(), outcome="moot: erased" if kind == ERASED else "moot: a newer one says the same")
    AppNotice.objects.bulk_create([AppNotice(app=app, sub=sub, kind=kind) for app in sites])
    transaction.on_commit(lambda: _soon(sub))
    return len(sites)


def again_erased():
    """Each `erased` that was given up (the site did not answer for a week) is to be sent
    again: an erased person never signs in there, which is how a site learns anything else
    it missed (fifth pass N5-L6-04). Returns how many."""
    from .models import AppNotice

    given_up = AppNotice.objects.filter(kind=ERASED, outcome__startswith="given up", app__in=list(settings.NOTIFY_RECEIVERS))
    pairs = set(given_up.values_list("app", "sub"))
    waiting = set(AppNotice.objects.filter(kind=ERASED, done__isnull=True).values_list("app", "sub"))
    again = [AppNotice(app=app, sub=sub, kind=ERASED) for app, sub in sorted(pairs - waiting)]
    AppNotice.objects.bulk_create(again)
    if again:
        transaction.on_commit(_soon)
    return len(again)


def note_everyone(kinds_for):
    """For every account a site knows: note what `kinds_for(user)` returns for it (a list of
    kinds). For the commands that speak about everyone at once. Returns how many accounts
    some site is to be told about."""
    from .models import KnownToSite, User

    ids = KnownToSite.objects.filter(site__in=list(settings.NOTIFY_RECEIVERS)).values_list("user_id", flat=True).distinct()
    count = 0
    for user in User.objects.filter(pk__in=list(ids)).iterator():
        told = [note(user, kind) for kind in kinds_for(user)]
        count += any(told)
    return count


# --- The sender ---------------------------------------------------------------------------

_state = threading.Condition()
_asked = _finished = 0
_sender = None


def _forget_sender():  # in a forked child the parent's thread does not exist
    global _state, _asked, _finished, _sender
    _state, _asked, _finished, _sender = threading.Condition(), 0, 0, None


os.register_at_fork(after_in_child=_forget_sender)


def _soon(sub=None):
    """Make the due calls now, without holding up the request that caused them: wake this
    process's one sender (starting it the first time)."""
    global _asked, _sender
    with _state:
        _asked += 1
        if _sender is None or not _sender.is_alive():
            _sender = threading.Thread(target=_send_when_asked, name="send-notices", daemon=True)
            _sender.start()
        _state.notify_all()


def _send_when_asked():
    global _finished
    while True:
        with _state:
            _state.wait_for(lambda: _finished < _asked)
            asked = _asked
        try:
            deliver(wait=True)
        except Exception:  # a thread has nobody to report to but the log
            log.exception("Telling the other sites failed")
        finally:
            connection.close()
            with _state:
                _finished = max(_finished, asked)
                _state.notify_all()


def flush(timeout=None):
    """Wait until this process's sender has tried every change noted here so far. True if
    it has; False if `timeout` (seconds) ran out first. Cron sends whatever is left."""
    with _state:
        if _sender is None or not _sender.is_alive():
            return _finished >= _asked
        return _state.wait_for(lambda: _finished >= _asked, timeout)


# A command (`erase_account`, `manage.py shell`, ...) exits right after its change, which
# would end the sender mid-call. So a process that is ending waits for it first.
atexit.register(lambda: flush(EXIT_WAIT))


def _lock_file():
    """One per database: two Argonauths on one machine have a sender each."""
    db = connection.settings_dict
    mark = hashlib.sha256(
        f"{settings.BASE_DIR}\0{db.get('ENGINE')}\0{db.get('HOST')}\0{db.get('PORT')}\0{db.get('NAME')}".encode()
    ).hexdigest()[:16]
    return settings.RUN_DIR / f"argonauth-send-notices-{mark}.lock"


@contextmanager
def _one_sender(wait):
    """Yields True while this is the only sender on the machine, False if another is at
    work (and `wait` is false, or it did not finish within LOCK_WAIT). The lock is the
    system's own (flock): it is let go of when its holder's file is closed, which happens
    when the holder dies, however it dies."""
    try:
        fd = os.open(_lock_file(), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        log.warning("No lock for sending notices (%s): sending without it", error)
        yield True
        return
    try:
        until = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait or time.monotonic() > until:
                    yield False
                    return
                time.sleep(0.2)
        yield True
    finally:
        os.close(fd)


def deliver(wait=True):
    """Make every call that is due. Returns (finished, to try again), or None when another
    sender is at work (it sends what is due; `wait` false: do not wait for it)."""
    with _one_sender(wait) as alone:
        if not alone:
            return None
        return _run()


def _run():
    from .models import AppNotice

    receivers = settings.NOTIFY_RECEIVERS
    finished = AppNotice.objects.filter(done__isnull=True).exclude(app__in=list(receivers)).update(
        done=timezone.now(), outcome="no address for this site any more"
    )
    again = 0
    silent = set()  # sites that did not answer at all in this run: tried again next run
    calling = {}  # site -> (notice, path), at most one call to each site at a time
    answers = queue.SimpleQueue()  # (site, status, problem) as each call ends
    while True:
        for site in receivers:
            if site in calling or site in silent:
                continue
            job, skipped = _next(site)
            finished += skipped
            if job is not None:
                notice, path, body = job
                calling[site] = (notice, path)
                receiver = receivers[site]
                # A plain thread per call in flight (one per site at most): an executor
                # would refuse work while the process is ending, when flush() still sends
                threading.Thread(
                    target=_call, args=(answers, site, receiver["url"] + path, receiver["secret"], body),
                    name=f"notice-call-{site}", daemon=True,
                ).start()
        if not calling:
            break
        if not connection.in_atomic_block:
            connection.close()  # no database connection is held while waiting on another site
        try:
            site, status, problem = answers.get(timeout=TIMEOUT + 5)
        except queue.Empty:  # cannot happen (every call ends by TIMEOUT); if it does, leave them to the next run
            for notice, _ in calling.values():
                again += 1
                _later(notice, "TimeoutError")
            break
        notice, path = calling.pop(site)
        if problem is not None:
            silent.add(site)
        if _settle(notice, path, status, problem):
            finished += 1
        else:
            again += 1
    return finished, again


def _call(answers, site, url, secret, body):
    try:
        answers.put((site, _post(url, secret, body), None))
    except Exception as error:  # noqa: BLE001  (whatever went wrong, it is an outcome)
        answers.put((site, None, type(error).__name__))


def _next(site):
    """The next call to make to this site, spoken for: ((notice, path, body) or None, how
    many waiting notices turned out to need no call and were finished on the way)."""
    from .models import AppNotice

    order = Case(*[When(kind=kind, then=Value(i)) for i, kind in enumerate(ORDER)], default=Value(len(ORDER)),
                 output_field=IntegerField())
    skipped = 0
    while True:
        notice = (
            AppNotice.objects.filter(app=site, done__isnull=True, next_try__lte=timezone.now())
            .annotate(order=order).order_by("order", "pk").first()
        )
        if notice is None:
            return None, skipped
        if not _take(notice):
            continue
        path, body, skip = _what_to_send(notice)
        if skip:
            _done(notice, skip)
            skipped += 1
            continue
        return (notice, path, body), skipped


def _take(notice):
    """Speak for this notice, so that no two senders ever both send it."""
    from .models import AppNotice

    now = timezone.now()
    return AppNotice.objects.filter(pk=notice.pk, done__isnull=True, next_try__lte=now).update(
        next_try=now + timedelta(seconds=LEASE)
    ) == 1


def _settle(notice, path, status, problem):
    """What the answer means. True when the notice is finished with, False to try again."""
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
    if status is not None and 300 <= status < 400:
        log.error("%s answered '%s' about %s with a redirect (HTTP %s), which is not followed. Not sent again.",
                  notice.app, notice.kind, notice.sub, status)
        return _done(notice, f"{status}: a redirect, not followed")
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
    if notice.kind == ACCOUNT and not user.is_active:
        return path, None, "switched off: its claims are sent when it is switched on again"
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
        type(notice).objects.filter(pk=notice.pk, done__isnull=True).update(done=now, outcome=f"given up: {problem}"[:200])
        return True
    wait = RETRY_AFTER[min(notice.attempts, len(RETRY_AFTER) - 1)]
    # (done__isnull: a newer notice may have made this one moot while it was being sent)
    type(notice).objects.filter(pk=notice.pk, done__isnull=True).update(
        attempts=notice.attempts + 1, next_try=now + timedelta(seconds=wait), outcome=str(problem)[:200]
    )
    log.warning("%s did not take '%s' about %s (%s): again in %s seconds", notice.app, notice.kind, notice.sub, problem, wait)
    return False


# --- One call -----------------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def _tls():
    try:
        import certifi  # the same authorities `requests` trusts
    except ImportError:  # pragma: no cover
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _left(until):
    left = until - time.monotonic()
    if left <= 0:
        raise TimeoutError(f"no answer within {TIMEOUT} seconds")
    return left


def _io(selector, sock, until, operation, want):
    """`operation` on a non-blocking socket, waiting for it as long as `until` allows."""
    while True:
        try:
            return operation()
        except ssl.SSLWantReadError:
            events = selectors.EVENT_READ
        except ssl.SSLWantWriteError:
            events = selectors.EVENT_WRITE
        except BlockingIOError:
            events = want
        selector.register(sock, events)
        try:
            ready = selector.select(_left(until))
        finally:
            selector.unregister(sock)
        if not ready:
            raise TimeoutError(f"no answer within {TIMEOUT} seconds")


def _blank_line_after(buffer):
    """What follows the end of the headers at the start of `buffer`, or None if not there yet."""
    for end in (b"\r\n", b"\n"):
        if buffer.startswith(end):
            return buffer[len(end):]
    for end in (b"\r\n\r\n", b"\n\n"):
        at = buffer.find(end)
        if at >= 0:
            return buffer[at + len(end):]
    return None


# Name lookups are made by threads of their own, so that a call can stop waiting for one at
# its deadline: the system's resolver cannot be interrupted, and may take thirty seconds to
# give up (fifth pass N5-L6-01). A lookup still running when its call has ended keeps its
# thread until the resolver answers. At most this many run at once, so a resolver that hangs
# holds at most these; a later lookup waits for one to come free, inside its own deadline.
# (Plain threads, not an executor: a process that is ending, as a management command does
# just after its change, still makes its calls, and an executor refuses work by then.)
_LOOKUPS = threading.BoundedSemaphore(4)


def _connect(host, port, until):
    """A connected socket to `host`, the name looked up and every address it has tried in
    turn, all within the deadline `until`. Raises OSError (TimeoutError when out of time)."""
    if not _LOOKUPS.acquire(timeout=_left(until)):
        raise TimeoutError(f"no answer within {TIMEOUT} seconds (looking up {host})")
    found, done = {}, threading.Event()

    def look_up():
        try:
            found["addresses"] = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except OSError as failed:
            found["error"] = failed
        finally:
            _LOOKUPS.release()
            done.set()

    threading.Thread(target=look_up, name="notice-lookup", daemon=True).start()
    if not done.wait(_left(until)):
        raise TimeoutError(f"no answer within {TIMEOUT} seconds (looking up {host})")
    if "error" in found:
        raise found["error"]
    error = OSError(f"{host} has no address")
    for family, kind, proto, _name, address in found["addresses"]:
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(_left(until))
            sock.connect(address)
            return sock
        except OSError as failed:
            sock.close()
            error = failed
            if isinstance(failed, TimeoutError) or _left(until) <= 0.001:
                raise TimeoutError(f"no answer within {TIMEOUT} seconds") from None
    raise error


def _post(url, secret, body):
    """POST `body` (JSON, or nothing) to `url` and return the answer's status. Bounded in
    every way a receiver could stretch it: the whole call ends within TIMEOUT seconds, at
    most MOST_READ bytes are read, the body of the answer is never read (nor unpacked: none
    is asked for), and a redirect is just a status. Raises OSError (TimeoutError among them)
    or ValueError when there is no status to be had."""
    until = time.monotonic() + TIMEOUT
    parts = urlsplit(url)
    https = parts.scheme == "https"
    data = b"" if body is None else json.dumps(body).encode()
    head = [
        f"POST {parts.path or '/'} HTTP/1.1",
        f"Host: {parts.netloc}",
        f"Authorization: Bearer {secret}",
        "User-Agent: PC-Account",
        "Accept-Encoding: identity",
        "Connection: close",
        f"Content-Length: {len(data)}",
    ]
    if body is not None:
        head.append("Content-Type: application/json")
    request = ("\r\n".join(head) + "\r\n\r\n").encode() + data
    sock = _connect(parts.hostname, parts.port or (443 if https else 80), until)
    try:
        if https:
            sock = _tls().wrap_socket(sock, server_hostname=parts.hostname, do_handshake_on_connect=False)
        sock.setblocking(False)
        with selectors.DefaultSelector() as selector:
            if https:
                _io(selector, sock, until, sock.do_handshake, selectors.EVENT_READ)
            sent = 0
            while sent < len(request):
                sent += _io(selector, sock, until, lambda: sock.send(request[sent:]), selectors.EVENT_WRITE)
            return _status(selector, sock, until)
    finally:
        sock.close()


def _status(selector, sock, until):
    seen, read = b"", 0

    def more():
        nonlocal seen, read
        if read >= MOST_READ:
            raise ValueError("no status in the first part of the answer")
        chunk = _io(selector, sock, until, lambda: sock.recv(4096), selectors.EVENT_READ)
        if not chunk:
            raise ConnectionError("closed without an answer")
        seen += chunk
        read += len(chunk)

    while True:
        while b"\n" not in seen:
            more()
        line, _, seen = seen.partition(b"\n")
        words = line.split(None, 2)
        if len(words) < 2 or not words[0].startswith(b"HTTP/") or not (words[1].isdigit() and len(words[1]) == 3):
            raise ValueError("not an HTTP answer")
        status = int(words[1])
        if status < 100:
            raise ValueError("not an HTTP status")
        if status >= 200:
            return status
        # An interim answer (1xx): its headers, then the real answer
        while (rest := _blank_line_after(seen)) is None:
            more()
        seen = rest


def connect():
    """A change to a link, however it is made (an app's report, the admin, a command)."""
    from django.db.models.signals import post_delete, post_save

    from links.models import Link

    def saved(sender, instance, created=False, **kwargs):
        if created:
            known_through_link(instance)  # before the note: the link's own site is told of it
        note(instance.user_id, LINKS)

    def changed(sender, instance, **kwargs):
        note(instance.user_id, LINKS)

    post_save.connect(saved, sender=Link, weak=False, dispatch_uid="tell-links-saved")
    post_delete.connect(changed, sender=Link, weak=False, dispatch_uid="tell-links-deleted")
