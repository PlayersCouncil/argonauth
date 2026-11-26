"""The fourth pass's fixes to the callback that tells the Council's other sites when an
account changes (accounts/notices.py): who is told about whom (Ketura's Decision 11 and its
amendment; W-01), what a slow, broken or hostile site can do to the sender (W-02, W-16),
calls that must not wait behind others (W-03), switching off (W-11) and the smaller gaps
(W-17). The sites are real HTTP servers on this machine (tests/receiver.py)."""
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import transaction
from django.test import Client as Browser
from django.utils import timezone

from accounts import erasure, notices
from accounts.models import AppNotice, KnownToSite, User
from tests.helpers import make_client, make_user, sign_in_app, sign_up, userinfo
from tests.receiver import Receiver, closed_port, gzip_bomb

pytestmark = pytest.mark.django_db
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def gemp(settings):
    with Receiver() as site:
        settings.NOTIFY_RECEIVERS = {"gemp": site.config()}
        yield site


@pytest.fixture
def two(settings):
    """GEMP and RedBook, both told."""
    with Receiver() as gemp, Receiver(secret="r" * 64) as redbook:
        settings.NOTIFY_RECEIVERS = {"gemp": gemp.config(), "redbook": redbook.config()}
        yield gemp, redbook


def knows(user, *sites):
    for site in sites:
        KnownToSite.objects.get_or_create(user=user, site=site, defaults={"how": KnownToSite.SIGN_IN})
    return user


def due_now():
    AppNotice.objects.filter(done__isnull=True).update(next_try=timezone.now())


def send():
    call_command("send_notices")


# --- Decision 11: who is told about whom ---------------------------------------------------

def test_a_sign_up_nobody_confirmed_is_told_to_nobody_however_it_is_changed(two):
    """W-01: Register with someone else's address; rename it, switch it off, erase it: no
    call to any site, and nothing written down to send."""
    gemp, redbook = two
    assert sign_up(Browser(), username="stranger", email="victim@example.org", display_name="Typed").status_code == 302
    user = User.objects.get(username="stranger")
    knows(user, "gemp", "redbook")  # even were a site to know it, it has no confirmed address
    user.display_name = "Renamed"
    user.save()
    user.is_active = False
    user.save()
    erasure.erase(User.objects.get(pk=user.pk))
    send()
    assert gemp.calls == [] and redbook.calls == [] and not AppNotice.objects.exists()


def test_an_account_that_has_signed_in_nowhere_is_told_to_nobody(two):
    """Decision 11, rule 2: no call of any kind before the account has signed in to a site."""
    gemp, redbook = two
    user = make_user()
    user.display_name = "Mr Underhill"
    user.save()
    notices.note(user, notices.PASSWORD)
    user.is_active = False
    user.save()
    user.is_active = True
    user.save()
    erasure.erase(User.objects.get(pk=user.pk))
    send()
    assert gemp.calls == [] and redbook.calls == [] and not AppNotice.objects.exists()


def test_a_sign_in_makes_the_site_know_the_account_without_a_call_and_then_only_that_site_hears(two):
    """The record is made when the sign-in's code is redeemed; the sign-in itself sends
    nothing; a later change reaches that site and no other."""
    gemp, redbook = two
    make_client("gemp")  # a client named after its site is that site's
    user = make_user()
    user.display_name = "Before"  # before the sign-in: never sent later
    user.save()
    assert not KnownToSite.objects.exists()
    sign_in_app(user)
    known = KnownToSite.objects.get()
    assert (known.user_id, known.site, known.how) == (user.pk, "gemp", "sign-in") and known.last_sign_in
    send()
    assert gemp.calls == [] and redbook.calls == []
    user.display_name = "After"
    user.save()
    send()
    assert gemp.paths() == [str(user.pk)] and json.loads(gemp.calls[0].body)["display_name"] == "After"
    assert redbook.calls == []


def test_an_authorization_that_is_never_redeemed_makes_no_record(gemp):
    from tests.helpers import authorize, code_from

    make_client("gemp")
    user = make_user()
    browser = Browser()
    browser.force_login(user)
    code_from(authorize(browser)[0])
    assert not KnownToSite.objects.exists()


def test_two_clients_of_one_site_are_one_site_and_a_client_of_no_site_counts_for_none(gemp):
    from tests.helpers import REDIRECT  # noqa: F401

    make_client("gemp")
    make_client("gemp-dev")
    make_client("reference-client", system="gemp")  # asserts for GEMP, but is no site
    user = make_user()
    sign_in_app(user, client_id="gemp")
    sign_in_app(user, client_id="gemp-dev")
    other = make_user("sam", "Samwise")
    sign_in_app(other, client_id="reference-client")
    assert list(KnownToSite.objects.values_list("user_id", "site")) == [(user.pk, "gemp")]


def test_a_link_in_a_sites_system_makes_it_know_the_account_and_its_links_call_is_sent(two):
    """The amendment: an admin's link to a GEMP account says there is a GEMP account. GEMP's
    site knows the account from then on and is sent the `links` call at once; RedBook, which
    only sees GEMP's links, is not. A link in a system no site's client speaks for tells
    nobody new."""
    from links.models import Link
    from links.services import create_link

    gemp, redbook = two
    make_client("gemp", system="gemp")
    make_client("redbook", system="", visible={"tlhh": "all", "gemp": "primary"})
    user = make_user()
    create_link(user=user, system="tlhh", external_id="881", external_name="frodo_b", proof="email",
                linked_by="admin", by_admin=True)
    send()
    assert not KnownToSite.objects.exists() and gemp.calls == [] and redbook.calls == []
    create_link(user=user, system="gemp", external_id="900001", external_name="Frodo", proof="admin",
                linked_by="admin", by_admin=True)
    assert list(KnownToSite.objects.values_list("site", "how")) == [("gemp", "link")]
    send()
    assert gemp.paths() == [f"{user.pk}/links"] and redbook.calls == []
    Link.objects.filter(user=user, system="gemp").delete()  # lasting: removing it is told too
    user.is_active = False
    user.save()
    send()
    assert gemp.paths()[1:] == [f"{user.pk}/disabled", f"{user.pk}/signed-out", f"{user.pk}/links"]
    assert redbook.calls == []


def test_a_link_to_an_unconfirmed_sign_up_is_recorded_and_sends_nothing(gemp):
    from links.services import create_link

    make_client("gemp", system="gemp")
    sign_up(Browser(), username="waiting", email="waiting@example.org", display_name="Waiting")
    user = User.objects.get(username="waiting")
    create_link(user=user, system="gemp", external_id="900009", external_name="W", proof="admin",
                linked_by="admin", by_admin=True)
    assert KnownToSite.objects.filter(user=user, site="gemp").exists()
    send()
    assert gemp.calls == []


def test_an_erasure_is_told_to_the_sites_that_knew_the_account(two):
    """Who to tell is read before the erasure removes anything (the confirmed address goes)."""
    gemp, redbook = two
    user = knows(make_user(), "redbook")
    erasure.erase(user)
    send()
    assert redbook.paths() == [f"{user.pk}/erased"] and gemp.calls == []


def test_the_link_api_says_an_unconfirmed_sign_up_is_not_active():
    """The look-up by `sub` and by ID: `active` is false for an account nobody can sign in to."""
    from links.models import Link
    from tests.helpers import basic

    make_client("gemp", system="gemp")
    sign_up(Browser(), username="waiting", email="waiting@example.org", display_name="Waiting")
    waiting = User.objects.get(username="waiting")
    Link.objects.create(user=waiting, system="gemp", external_id="900010", external_name="W", proof="admin", linked_by="admin")
    confirmed = make_user()
    app = Browser()
    by_sub = lambda user: app.get(f"/api/v1/links?sub={user.pk}", HTTP_AUTHORIZATION=basic()).json()["active"]  # noqa: E731
    assert by_sub(waiting) is False and by_sub(confirmed) is True
    assert app.get("/api/v1/links/900010", HTTP_AUTHORIZATION=basic()).json()["active"] is False


def test_a_client_says_which_site_it_is(capsys):
    from oidc.clients import save_client, site_for_client_id

    assert [site_for_client_id(c) for c in ("gemp", "GEMP-dev", "redbook-test", "gempish", "reference-client")] == [
        "gemp", "gemp", "redbook", "", ""]
    client = make_client("gemp-live")
    assert client.argonauth.site == "gemp"
    call_command("client", "save", "gemp-live", "--name", "GEMP", "--redirect-uri", "https://app.example/callback",
                 "--site", "none")
    assert "site         -" in capsys.readouterr().out
    client.argonauth.refresh_from_db()
    assert client.argonauth.site == ""
    save_client(client_id="gemp-live", name="GEMP", redirect_uris=["https://app.example/callback"])
    client.argonauth.refresh_from_db()
    assert client.argonauth.site == ""  # kept, not inferred again
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        save_client(client_id="x", name="X", redirect_uris=["https://app.example/callback"], site="nowhere")


def test_the_migrations_fill_in_sites_and_records_from_what_is_known():
    """links 0005 gives existing clients their site from their ID (not from the system they
    assert: the reference client asserts GEMP's); accounts 0014 makes each existing link's
    site know its account (the amendment's backfill). Their data steps, run on today's tables."""
    import importlib

    from django.apps import apps

    from links.models import ClientProfile, Link

    for client_id, system in (("gemp", "gemp"), ("redbook-dev", ""), ("reference-client", "gemp")):
        make_client(client_id, system=system)
    ClientProfile.objects.update(site="")
    person = make_user()
    Link.objects.create(user=person, system="gemp", external_id="1", external_name="F", proof="admin", linked_by="admin")
    KnownToSite.objects.all().delete()
    importlib.import_module("links.migrations.0005_client_site").fill(apps, None)
    assert dict(ClientProfile.objects.values_list("client_id", "site")) == {
        "gemp": "gemp", "redbook-dev": "redbook", "reference-client": ""}
    importlib.import_module("accounts.migrations.0014_known_to_site").from_links(apps, None)
    assert list(KnownToSite.objects.values_list("user_id", "site", "how")) == [(person.pk, "gemp", "link")]


# --- W-02, W-16: what a site can do to the sender ----------------------------------------

def _time(fn):
    started = time.monotonic()
    result = fn()
    return result, time.monotonic() - started


def test_a_site_that_trickles_its_answer_cannot_hold_a_call_past_its_deadline(gemp, monkeypatch):
    monkeypatch.setattr(notices, "TIMEOUT", 1.5)
    gemp.answer = ("trickle", 0.3)  # the first line itself, a byte at a time: never a read timeout
    user = knows(make_user(), "gemp")
    notices.note(user, notices.SIGNED_OUT)
    result, took = _time(notices.deliver)
    assert result == (0, 1) and took < 1.5 + 1, f"{took:.1f} s"
    assert AppNotice.objects.get().outcome == "TimeoutError"


def test_a_site_that_never_answers_is_left_after_the_deadline(gemp, monkeypatch):
    monkeypatch.setattr(notices, "TIMEOUT", 1)
    gemp.answer = ("never",)
    user = knows(make_user(), "gemp")
    notices.note(user, notices.SIGNED_OUT)
    notices.note(user, notices.PASSWORD)
    result, took = _time(notices.deliver)
    # a site that did not answer at all is not called again in the same run
    assert result == (0, 1) and len(gemp.calls) == 1 and took < 2.5


def test_a_huge_answer_is_not_read(gemp):
    gemp.answer = ("body", 256 << 20)
    user = knows(make_user(), "gemp")
    notices.note(user, notices.SIGNED_OUT)
    result, took = _time(notices.deliver)
    assert result == (1, 0) and took < 3
    assert gemp.body_bytes_sent < 8 << 20, f"{gemp.body_bytes_sent >> 20} MB of the answer were taken"


def test_a_gzip_bomb_is_neither_read_nor_unpacked(gemp):
    import tracemalloc

    gemp.answer = gzip_bomb(256 << 20)  # about 250 KB on the wire
    user = knows(make_user(), "gemp")
    notices.note(user, notices.SIGNED_OUT)
    tracemalloc.start()
    try:
        assert notices.deliver() == (1, 0)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 16 << 20, f"{peak >> 20} MB at the peak"
    assert "gzip" not in gemp.calls[0].headers.get("Accept-Encoding", "")


def test_one_stuck_site_does_not_delay_another(two, monkeypatch):
    """GEMP sorts first and never answers; RedBook's calls are made at once, all of them."""
    monkeypatch.setattr(notices, "TIMEOUT", 2)
    gemp, redbook = two
    gemp.answer = ("never",)
    people = [knows(make_user(f"p{i}", f"P {i}"), "gemp", "redbook") for i in range(5)]
    for person in people:
        notices.note(person, notices.SIGNED_OUT)
    started = time.monotonic()
    send()
    assert len(redbook.calls) == 5
    assert max(call.at for call in redbook.calls) - started < 1, "RedBook waited on GEMP"
    assert AppNotice.objects.filter(app="redbook", done__isnull=False).count() == 5


def test_a_redirect_ends_the_call_and_is_not_followed(gemp, caplog):
    import logging

    with Receiver() as elsewhere:
        gemp.answer = ("redirect", elsewhere.url + "/x")
        user = knows(make_user(), "gemp")
        notices.note(user, notices.SIGNED_OUT)
        with caplog.at_level(logging.ERROR, logger="accounts.notices"):
            assert notices.deliver() == (1, 0)
        assert elsewhere.calls == [] and AppNotice.objects.get().outcome.startswith("307")
        assert "redirect" in caplog.text


def test_only_one_sender_runs_at_a_time(gemp, capsys):
    """While another sender holds the lock, the cron job sends nothing and says so."""
    user = knows(make_user(), "gemp")
    notices.note(user, notices.SIGNED_OUT)
    with notices._one_sender(wait=False) as alone:
        assert alone
        send()
        assert "another sender is at work" in capsys.readouterr().out and gemp.calls == []
        assert notices.deliver(wait=False) is None
    send()
    assert gemp.paths() == [f"{user.pk}/signed-out"]


def test_the_lock_is_let_go_of_when_its_holder_dies(gemp):
    path = str(notices._lock_file())
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import fcntl, os, sys, time
        fd = os.open({path!r}, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        print("held", flush=True)
        time.sleep(60)
    """)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        assert notices.deliver(wait=False) is None
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(10)
        assert notices.deliver(wait=False) == (0, 0)
    finally:
        holder.kill()


# --- W-03: calls that must not wait ---------------------------------------------------------

def test_switching_off_is_sent_though_the_claims_call_keeps_failing(gemp):
    user = knows(make_user(), "gemp")
    gemp.answer = lambda kind: 500 if kind == "account" else 200
    user.display_name = "A Name Their Database Rejects"
    user.save()
    send()
    user.is_active = False
    user.save()
    send()  # the failing claims call is not due yet; it does not matter
    assert gemp.kinds() == ["account", "disabled", "signed-out"]
    due_now()
    send()  # and once due, it is not sent for an account that is off
    assert gemp.kinds() == ["account", "disabled", "signed-out"]
    assert "switched off" in AppNotice.objects.get(kind="account").outcome


def test_a_links_call_retried_for_long_holds_nothing_back(gemp):
    """GEMP answers 503 to /links when it cannot look the links up: the other calls go."""
    user = knows(make_user(), "gemp")
    gemp.answer = lambda kind: 503 if kind == "links" else 200
    notices.note(user, notices.LINKS)
    send()
    notices.note(user, notices.SIGNED_OUT)
    erasure_free = notices.note(user, notices.PASSWORD)
    assert erasure_free == 1
    send()
    assert gemp.kinds() == ["links", "signed-out", "password"]


def test_the_calls_that_end_sessions_go_first(gemp):
    user = knows(make_user(), "gemp")
    gemp.answer = 503
    notices.note(user, notices.LINKS)
    notices.note(user, notices.ACCOUNT)
    notices.note(user, notices.PASSWORD)
    notices.note(user, notices.SIGNED_OUT)
    send()
    due_now()
    gemp.answer = 200
    send()
    assert gemp.kinds() == ["signed-out", "password", "account", "links"] * 2


def test_erased_makes_everything_else_moot_and_a_newer_call_an_older_one(gemp):
    user = knows(make_user(), "gemp")
    gemp.answer = 503
    for _ in range(3):
        notices.note(user, notices.ACCOUNT)
    assert AppNotice.objects.filter(done__isnull=True).count() == 1  # the newest only
    notices.note(user, notices.LINKS)
    erasure.erase(user)
    assert list(AppNotice.objects.filter(done__isnull=True).values_list("kind", flat=True)) == ["erased"]
    gemp.answer = 200
    send()
    assert gemp.kinds() == ["erased"]


# --- W-11: switching off --------------------------------------------------------------------

def test_switching_off_ends_the_apps_tokens_too():
    make_client()
    user = make_user()
    token = sign_in_app(user)["access_token"]
    user.is_active = False
    user.save()
    user.is_active = True
    user.save()
    assert userinfo(token).status_code == 401


def test_off_and_on_again_reaches_a_site_that_missed_the_first_call(settings):
    """README's recipe for signing someone out (untick Active, save, tick it again): the site
    was down for both saves, and is told `signed-out` when it is back."""
    user = knows(make_user(), "gemp")
    settings.NOTIFY_RECEIVERS = {"gemp": {"url": closed_port(), "secret": "n" * 64}}
    user.is_active = False
    user.save()
    send()
    user.is_active = True
    user.save()
    with Receiver() as gemp:
        settings.NOTIFY_RECEIVERS = {"gemp": gemp.config()}
        due_now()
        send()
        assert "signed-out" in gemp.kinds() and "account" in gemp.kinds() and "disabled" not in gemp.kinds()


# --- W-17: the smaller gaps -----------------------------------------------------------------

def test_switching_on_again_and_confirming_an_address_send_the_claims(gemp):
    from allauth.account import signals
    from allauth.account.models import EmailAddress

    user = knows(make_user(), "gemp")
    User.objects.filter(pk=user.pk).update(is_active=False)
    user.refresh_from_db()
    user.is_active = True
    user.save()
    send()
    assert gemp.kinds() == ["account"]
    address = EmailAddress.objects.create(user=user, email="second@example.com", verified=True)
    signals.email_confirmed.send(sender=EmailAddress, request=None, email_address=address)
    send()
    assert gemp.kinds() == ["account", "account"]


def test_ending_everyones_sessions_tells_each_site_about_the_accounts_it_knows(two):
    gemp, redbook = two
    frodo = knows(make_user(), "gemp")
    sam = knows(make_user("sam", "Samwise"), "gemp", "redbook")
    make_user("pippin", "Peregrin")  # known to no site
    call_command("end_all_sessions", "--yes")  # made before the command returns: no cron
    assert sorted(gemp.paths()) == sorted([f"{frodo.pk}/signed-out", f"{sam.pk}/signed-out"])
    assert redbook.paths() == [f"{sam.pk}/signed-out"]


def test_after_a_restore_one_command_tells_every_site_again(two):
    gemp, redbook = two
    frodo = knows(make_user(), "gemp")
    sam = knows(make_user("sam", "Samwise"), "redbook")
    User.objects.filter(pk=sam.pk).update(is_active=False)
    make_user("pippin", "Peregrin")
    call_command("send_notices", "--tell-again")
    assert gemp.paths() == [f"{frodo.pk}", f"{frodo.pk}/links"]
    assert redbook.paths() == [f"{sam.pk}/disabled", f"{sam.pk}/signed-out"]


@pytest.mark.django_db(transaction=True)
def test_a_change_made_in_a_process_that_then_ends_reaches_the_site_first(tmp_path):
    """A command (`erase_account`, `manage.py shell`) exits right after its change: the
    process waits for its sender before it ends, so the call is made then, not by cron."""
    with Receiver() as gemp:
        script = textwrap.dedent(f"""
            import django, os, sys
            django.setup()
            from django.conf import settings
            from django.core.management import call_command
            from django.db import transaction
            call_command("migrate", verbosity=0)
            from allauth.account.models import EmailAddress
            from accounts import notices
            from accounts.models import KnownToSite, User
            settings.NOTIFY_RECEIVERS = {{"gemp": {gemp.config()!r}}}
            user = User.objects.create_user(username="frodo", email="f@example.com", password="x", display_name="F")
            EmailAddress.objects.create(user=user, email="f@example.com", verified=True, primary=True)
            KnownToSite.objects.create(user=user, site="gemp", how="sign-in")
            with transaction.atomic():
                notices.note(user, notices.SIGNED_OUT)
            print("noted", user.pk, flush=True)
        """)
        # A database file of its own, whichever database the suite itself is run against
        env = {**os.environ, "DJANGO_SETTINGS_MODULE": "tests.settings", "ARGONAUTH_DB_ENGINE": "sqlite",
               "ARGONAUTH_DB_NAME": str(tmp_path / "db.sqlite3"),
               "PYTHONPATH": f"{REPO / 'app'}{os.pathsep}{REPO}"}
        done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
        sub = done.stdout.split()[-1]
        assert gemp.paths() == [f"{sub}/signed-out"]


@pytest.mark.parametrize("url", [
    "https://name:password@gemp.example.org/api",
    "https://gemp.example.org/api?key=1",
    "https://gemp.example.org/api#here",
    "https://gemp.example.org/api?",
])
def test_a_notify_address_with_a_name_a_query_or_a_fragment_is_refused_at_start(url):
    from tests.test_settings import PROD, load

    refused = load({**PROD, "ARGONAUTH_NOTIFY_URL_GEMP": url, "ARGONAUTH_NOTIFY_SECRET_GEMP": "s" * 64},
                   "import argonauth.settings")
    assert refused.returncode and "must be a plain address" in refused.stderr
