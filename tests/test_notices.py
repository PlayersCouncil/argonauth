"""Telling the Council's other sites when an account changes (accounts/notices.py).

The other sites are stood in for by real HTTP servers on this machine (tests/receiver.py):
what is asserted is what reaches them, to whom, and what each kind of answer leads to.
How the sender holds up against a site that misbehaves, and who is told about whom
(Decision 11), are in tests/test_pass4_notices.py."""
import logging
from datetime import timedelta
from pathlib import Path

import pytest
import json
from django.core.management import call_command
from django.db import transaction
from django.test import Client as Browser
from django.utils import timezone

from accounts import erasure, notices, signout
from accounts.models import AppNotice, User
from tests.helpers import PASSWORD, make_user
from tests.receiver import Receiver, closed_port

pytestmark = pytest.mark.django_db
REPO = Path(__file__).resolve().parent.parent


def knows(user, *sites):
    """These sites know the account, as after a sign-in to one of their clients."""
    from accounts.models import KnownToSite

    for site in sites:
        KnownToSite.objects.get_or_create(user=user, site=site, defaults={"how": KnownToSite.SIGN_IN})
    return user


@pytest.fixture
def sites(settings):
    """RedBook, a real HTTP server on this machine. `sites.gemp` is a second, set up only
    when a test asks for it in NOTIFY_RECEIVERS."""
    with Receiver() as redbook, Receiver(secret="g" * 64, base="/pc-account") as gemp:
        settings.NOTIFY_RECEIVERS = {"redbook": redbook.config()}
        redbook.gemp = gemp
        yield redbook


def later(**how_long):
    """Every unfinished notice is due as if this much time had passed."""
    for notice in AppNotice.objects.filter(done__isnull=True):
        AppNotice.objects.filter(pk=notice.pk).update(
            next_try=notice.next_try - timedelta(**how_long), made=notice.made - timedelta(**how_long)
        )


# --- What is noted, and what is sent for it -----------------------------------

def test_with_no_site_to_tell_nothing_is_written_down():
    user = make_user()
    user.display_name = "Mr Underhill"
    user.save()
    signout.everywhere(user)
    erasure.erase(user)
    assert not AppNotice.objects.exists()


def test_a_new_name_is_told_with_the_claims_userinfo_gives(sites):
    user = knows(make_user(), "redbook")
    user.username, user.display_name, user.language = "Underhill", "Mr Underhill", "fr"
    user.save()
    assert [(n.app, n.sub, n.kind) for n in AppNotice.objects.all()] == [("redbook", str(user.pk), "account")]  # one for the save, not three
    assert notices.deliver() == (1, 0)
    (call,) = sites.calls
    assert call.path == f"/api/argonauth/v1/accounts/{user.pk}"
    assert call.headers["Authorization"] == "Bearer " + sites.secret and call.headers["User-Agent"] == "PC-Account"
    assert call.headers["Content-Type"] == "application/json" and call.headers["Accept-Encoding"] == "identity"
    claims = json.loads(call.body)
    assert claims == {
        "sub": str(user.pk), "preferred_username": "Underhill", "display_name": "Mr Underhill", "name": "Mr Underhill",
        "locale": "fr", "email": "frodo@example.com", "email_verified": True,
    }
    from allauth.idp.oidc.adapter import get_adapter

    assert claims == get_adapter().get_claims("userinfo", user, None, ("openid", "profile", "email"))
    notice = AppNotice.objects.get()
    assert notice.done and notice.outcome == "200"
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1  # told once


def test_a_save_that_changes_nothing_the_sites_keep_tells_nobody(sites):
    user = make_user()
    user.last_login = timezone.now()
    user.save()
    assert not AppNotice.objects.exists()


def test_every_site_with_an_address_is_told_each_with_its_own_secret(sites, settings):
    settings.NOTIFY_RECEIVERS = {"redbook": sites.config(), "gemp": sites.gemp.config()}
    user = knows(make_user(), "redbook", "gemp")
    notices.note(user, notices.PASSWORD)
    notices.deliver()
    assert [(c.path, c.headers["Authorization"]) for c in sites.calls] == [
        (f"/api/argonauth/v1/accounts/{user.pk}/password", "Bearer " + "n" * 64)]
    assert [(c.path, c.headers["Authorization"]) for c in sites.gemp.calls] == [
        (f"/pc-account/accounts/{user.pk}/password", "Bearer " + "g" * 64)]
    assert all(call.body == "" and call.headers["Content-Length"] == "0" for call in sites.calls + sites.gemp.calls)


def test_switched_on_again_before_it_was_sent_is_told_as_signed_out_and_its_claims_not_as_switched_off(sites):
    user = knows(make_user(), "redbook")
    user.is_active = False
    user.save()
    user.is_active = True
    user.save()
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/signed-out", str(user.pk)]
    assert "switched on again" in AppNotice.objects.get(kind="disabled").outcome


def test_an_erasure_is_told_and_nothing_else_about_the_account_is(sites):
    user = knows(make_user(), "redbook")
    user.display_name = "Soon Gone"
    user.save()
    with transaction.atomic():
        erasure.erase(user)
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/erased"]
    assert all(call.body == "" for call in sites.calls)  # no name or address goes with it
    assert not AppNotice.objects.filter(done__isnull=True).exists()


def test_an_admins_delete_is_told_as_an_erasure_though_the_account_is_gone(sites):
    from accounts.admin_actions import delete_account

    user = knows(make_user(), "redbook")
    sub = str(user.pk)
    delete_account(user)
    assert not User.objects.filter(pk=sub).exists()
    notices.deliver()
    assert sites.paths() == [f"{sub}/erased"]


def test_signing_an_account_out_of_everything_is_told(sites):
    user = knows(make_user(), "redbook")
    with transaction.atomic():
        signout.everywhere(user)
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/signed-out"]


def test_a_new_password_is_told_whoever_set_it(sites):
    user = knows(make_user(), "redbook")
    browser = Browser()
    browser.force_login(user)
    new = "another horse battery staple"
    assert browser.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}).status_code == 302
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/password"]
    # ...and when an admin's form set it
    from accounts.admin_actions import password_form_used

    password_form_used(user, by="admin")
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/password"] * 2


def test_a_replaced_address_is_told_after_the_sign_out_that_goes_with_it(sites):
    from accounts.admin_actions import replace_email

    user = knows(make_user(), "redbook")
    replace_email(user, "new@example.com", by="admin", reason="Mailbox lost")
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/signed-out", str(user.pk)]
    assert json.loads(sites.calls[-1].body)["email"] == "new@example.com"


def test_a_link_made_or_removed_is_told_without_saying_which(sites):
    from links.models import Link
    from links.services import create_link

    user = knows(make_user(), "redbook")
    create_link(user=user, system="gemp", external_id="900001", external_name="Frodo", proof="password", linked_by="gemp")
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/links"] and sites.calls[0].body == ""
    Link.objects.filter(user=user).delete()
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/links"] * 2


def test_a_change_that_is_rolled_back_tells_nobody(sites):
    user = knows(make_user(), "redbook")
    with pytest.raises(RuntimeError), transaction.atomic():
        user.display_name = "Never Was"
        user.save()
        raise RuntimeError
    assert not AppNotice.objects.exists()


def test_the_calls_are_made_as_soon_as_the_change_is_kept_and_not_before(sites, monkeypatch, django_capture_on_commit_callbacks):
    started = []
    monkeypatch.setattr(notices, "_soon", started.append)
    user = knows(make_user(), "redbook")
    with django_capture_on_commit_callbacks(execute=True):
        user.display_name = "Mr Underhill"
        user.save()
        assert started == []
    assert started == [str(user.pk)]


@pytest.mark.django_db(transaction=True)
def test_a_change_saved_outside_any_transaction_is_never_told_before_it_is_in_the_database(sites, monkeypatch):
    """The change is noticed as it is about to be saved. The calls must not start until it
    has been: started early, they would send the old name and count the site as told."""
    seen = []
    monkeypatch.setattr(notices, "_soon", lambda sub: seen.append(User.objects.get(pk=sub).display_name))
    user = knows(make_user(), "redbook")
    user.display_name = "Mr Underhill"
    user.save()
    assert seen == ["Mr Underhill"]
    # ...and a save that fails leaves nothing to tell, and no line in the account log
    from accounts.models import AccountEvent

    make_user("sam", "Samwise")
    lines = AccountEvent.objects.count()
    user.username = "sam"
    with pytest.raises(Exception):
        user.save()
    assert AppNotice.objects.count() == 1 and AccountEvent.objects.count() == lines


@pytest.mark.django_db(transaction=True)
def test_one_thread_makes_the_calls_and_survives_a_failure(sites, monkeypatch):
    """The change's commit wakes this process's one sender (a daemon thread, the same one
    every time, not one per change); a failure in it is logged and it carries on."""
    import threading

    user = knows(make_user(), "redbook")
    for name in ("Mr Underhill", "Mr Took"):
        user.display_name = name
        user.save()
        assert notices.flush(10)
    senders = [t for t in threading.enumerate() if t.name == "send-notices"]
    assert len(senders) == 1 and senders[0].daemon
    assert sites.paths() == [str(user.pk)] * 2
    real = notices.deliver
    monkeypatch.setattr(notices, "deliver", lambda wait=True: 1 / 0)
    notices._soon()
    assert notices.flush(10)  # logged, not raised
    monkeypatch.setattr(notices, "deliver", real)
    notices.note(user, notices.SIGNED_OUT)
    assert notices.flush(10) and sites.paths()[-1] == f"{user.pk}/signed-out"


# --- What each answer leads to -------------------------------------------------

@pytest.mark.parametrize("answer", [500, 502, 503, 429, "refused", ("never",)])
def test_a_site_that_does_not_answer_is_tried_again_later_and_later(sites, answer, settings, monkeypatch):
    monkeypatch.setattr(notices, "TIMEOUT", 0.3)
    user = knows(make_user(), "redbook")
    notices.note(user, notices.DISABLED)
    User.objects.filter(pk=user.pk).update(is_active=False)
    if answer == "refused":
        settings.NOTIFY_RECEIVERS = {"redbook": {"url": closed_port(), "secret": "n" * 64}}
    else:
        sites.answer = answer
    waits = []
    for _ in range(9):
        before = timezone.now()
        assert notices.deliver() == (0, 1)
        notice = AppNotice.objects.get()
        assert notice.done is None
        waits.append(round((notice.next_try - before).total_seconds()))
        assert notices.deliver() == (0, 0)  # not yet due: nothing sent
        later(seconds=waits[-1] + 1)
    assert waits == [60, 300, 900, 3600, 3 * 3600, 6 * 3600, 12 * 3600, 12 * 3600, 12 * 3600]
    assert len(sites.calls) == (0 if answer == "refused" else 9) and AppNotice.objects.get().attempts == 9
    settings.NOTIFY_RECEIVERS = {"redbook": sites.config()}
    sites.answer = 200
    assert notices.deliver() == (1, 0) and AppNotice.objects.get().outcome == "200"


def test_after_a_week_it_is_given_up_and_the_admins_hear_of_it(sites, caplog):
    user = knows(make_user(), "redbook")
    notices.note(user, notices.SIGNED_OUT)
    sites.answer = 503
    later(days=7, seconds=1)
    with caplog.at_level(logging.ERROR, logger="accounts.notices"):
        assert notices.deliver() == (1, 0)
    notice = AppNotice.objects.get()
    assert notice.done and notice.outcome == "given up: 503"
    assert "could not be told 'signed-out'" in caplog.text and str(user.pk) in caplog.text
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1


def test_a_refusal_is_not_sent_again_and_the_admins_hear_of_it(sites, caplog):
    user = knows(make_user(), "redbook")
    notices.note(user, notices.SIGNED_OUT)
    sites.answer = 401
    with caplog.at_level(logging.ERROR, logger="accounts.notices"):
        assert notices.deliver() == (1, 0)
    assert AppNotice.objects.get().outcome == "401: refused" and "HTTP 401" in caplog.text
    assert sites.secret not in caplog.text  # the secret is never logged
    later(days=1)
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1


def test_errors_from_here_reach_the_admins_mail(settings):
    assert "mail_admins" in settings.LOGGING["loggers"]["accounts.notices"]["handlers"]


@pytest.mark.parametrize("kind,level", [("links", logging.INFO), ("password", logging.INFO), ("signed-out", logging.INFO),
                                        ("erased", logging.WARNING), ("disabled", logging.WARNING), ("account", logging.WARNING)])
def test_a_call_the_site_has_not_built_is_left_alone(sites, caplog, kind, level):
    """404 on one of the optional calls is a site that has not built it; on one of the
    three every site takes, it is a wrong address, and is said louder."""
    user = knows(make_user(), "redbook")
    notices.note(user, kind)
    if kind == "disabled":  # (else it is not sent: the account is on again)
        User.objects.filter(pk=user.pk).update(is_active=False)
    sites.answer = 404
    with caplog.at_level(logging.INFO, logger="accounts.notices"):
        assert notices.deliver() == (1, 0)
    assert AppNotice.objects.get().outcome.startswith("404: redbook does not take this call")
    assert [record.levelno for record in caplog.records] == [level]
    later(days=1)
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1


def test_one_accounts_failing_calls_do_not_hold_back_another_accounts(sites):
    frodo, sam = knows(make_user(), "redbook"), knows(make_user("sam", "Samwise"), "redbook")
    sites.answer = lambda kind: 503 if kind == "signed-out" else 200
    notices.note(frodo, notices.SIGNED_OUT)
    notices.note(sam, notices.LINKS)
    assert notices.deliver() == (1, 1)
    assert sorted(sites.paths()) == sorted([f"{frodo.pk}/signed-out", f"{sam.pk}/links"])


def test_one_site_being_down_does_not_keep_another_from_being_told(sites, settings):
    settings.NOTIFY_RECEIVERS = {"redbook": sites.config(), "gemp": {"url": closed_port(), "secret": "g" * 64}}
    user = knows(make_user(), "redbook", "gemp")
    notices.note(user, notices.SIGNED_OUT)
    assert notices.deliver() == (1, 1)
    assert AppNotice.objects.get(app="redbook").done and not AppNotice.objects.get(app="gemp").done


def test_a_notice_being_sent_is_spoken_for(sites):
    """No two senders ever both send one."""
    user = knows(make_user(), "redbook")
    notices.note(user, notices.SIGNED_OUT)
    notice = AppNotice.objects.get()
    assert notices._take(notice) and not notices._take(notice)
    assert notices.deliver() == (0, 0) and sites.calls == []
    later(seconds=notices.LEASE + 1)  # whoever took it died: it comes round again
    assert notices.deliver() == (1, 0)


def test_a_site_whose_address_was_taken_out_is_no_longer_called(sites, settings):
    user = knows(make_user(), "redbook")
    notices.note(user, notices.SIGNED_OUT)
    settings.NOTIFY_RECEIVERS = {}
    assert notices.deliver() == (1, 0) and sites.calls == []


# --- The jobs and the settings -------------------------------------------------

def test_the_cron_job_sends_what_is_due_and_says_so(sites, capsys):
    call_command("send_notices")
    assert capsys.readouterr().out == ""  # nothing to do: nothing in the cron log
    user = knows(make_user(), "redbook")
    notices.note(user, notices.SIGNED_OUT)
    call_command("send_notices")
    assert "1 finished, 0 still to send" in capsys.readouterr().out and len(sites.calls) == 1


def test_housekeeping_forgets_what_was_told_a_month_ago_and_keeps_what_is_still_to_tell(sites):
    user = make_user()
    for _ in range(3):
        AppNotice.objects.create(app="redbook", sub=str(user.pk), kind=notices.SIGNED_OUT)
    old, recent, waiting = AppNotice.objects.order_by("pk")
    AppNotice.objects.filter(pk=old.pk).update(done=timezone.now() - timedelta(days=31))
    AppNotice.objects.filter(pk=recent.pk).update(done=timezone.now() - timedelta(days=29))
    AppNotice.objects.filter(pk=waiting.pk).update(made=timezone.now() - timedelta(days=40))
    call_command("housekeeping")
    assert list(AppNotice.objects.order_by("pk")) == [recent, waiting]


def _receivers(**env):
    from tests.test_settings import PROD, load

    return load({**PROD, **env}, "import argonauth.settings as s; print(sorted(s.NOTIFY_RECEIVERS))")


def test_a_site_is_told_only_once_it_has_both_an_address_and_a_secret():
    nobody = _receivers()
    assert nobody.stdout.strip() == "[]", nobody.stderr
    both = _receivers(ARGONAUTH_NOTIFY_URL_REDBOOK="https://redbook.example/api/argonauth/v1/", ARGONAUTH_NOTIFY_SECRET_REDBOOK="s" * 64)
    assert both.stdout.strip() == "['redbook']", both.stderr
    refused = _receivers(ARGONAUTH_NOTIFY_URL_GEMP="https://gemp.example/x")
    assert refused.returncode and "ARGONAUTH_NOTIFY_SECRET_GEMP must be too" in refused.stderr
    # A secret with no address is a site not called yet: what deploy/new-env.sh leaves ready
    waiting = _receivers(ARGONAUTH_NOTIFY_SECRET_GEMP="s" * 64)
    assert waiting.stdout.strip() == "[]", waiting.stderr
    assert "full http(s) address" in _receivers(ARGONAUTH_NOTIFY_URL_GEMP="gemp:8080", ARGONAUTH_NOTIFY_SECRET_GEMP="s" * 64).stderr


def test_a_server_calls_only_over_https_and_with_a_long_secret():
    for url, secret in (("http://redbook.example/api", "s" * 64), ("https://redbook.example/api", "short")):
        refused = _receivers(ARGONAUTH_NOTIFY_URL_REDBOOK=url, ARGONAUTH_NOTIFY_SECRET_REDBOOK=secret)
        assert refused.returncode and "must be https, and its secret at least 32 characters" in refused.stderr
    # A dev machine may call a RedBook on the same machine, with RedBook's development secret
    local = _receivers(ARGONAUTH_LOCAL="1", ARGONAUTH_SITE_URL="http://localhost:1630",
                       ARGONAUTH_NOTIFY_URL_REDBOOK="http://host.docker.internal:1300/api/argonauth/v1",
                       ARGONAUTH_NOTIFY_SECRET_REDBOOK="redbook-dev-notify-secret")
    assert local.stdout.strip() == "['redbook']", local.stderr


def test_the_examples_the_compose_file_and_the_jobs_all_carry_it():
    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    for site in ("GEMP", "REDBOOK", "WIKI", "FORUM"):
        for name in (f"ARGONAUTH_NOTIFY_URL_{site}", f"ARGONAUTH_NOTIFY_SECRET_{site}"):
            assert f"{name}: ${{{name}:-}}" in compose
    for example in (".env.prod.example", ".env.local.example"):
        text = (REPO / "docker" / example).read_text()
        assert "ARGONAUTH_NOTIFY_URL_REDBOOK" in text and "ARGONAUTH_NOTIFY_SECRET_REDBOOK" in text
        assert "lotrtcgpc.net/api" not in text  # no example calls a live site
    # Tried again every five minutes by the jobs' container
    assert '("send_notices", ("every", 5 * 60),' in (REPO / "app" / "jobs.py").read_text()
