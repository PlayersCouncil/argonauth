"""Telling the Council's other sites when an account changes (accounts/notices.py).

The other sites are stood in for by a fake `requests.post`: what is asserted is what
would be sent, to whom, in what order, and what each kind of answer leads to."""
import logging
from datetime import timedelta
from pathlib import Path

import pytest
import requests
from django.core.management import call_command
from django.db import transaction
from django.test import Client as Browser
from django.utils import timezone

from accounts import erasure, notices, signout
from accounts.models import AppNotice, User
from tests.helpers import PASSWORD, make_user

pytestmark = pytest.mark.django_db
REPO = Path(__file__).resolve().parent.parent
REDBOOK = {"url": "https://redbook.example/api/argonauth/v1", "secret": "r" * 64}
GEMP = {"url": "https://gemp.example/pc-account", "secret": "g" * 64}


class Sites:
    """The other sites. `answers` maps a site's host to the status it gives (default 200),
    or to an exception it raises."""

    def __init__(self):
        self.calls, self.answers = [], {}

    def post(self, url, json=None, headers=None, timeout=None, allow_redirects=None):
        host = url.split("/")[2]
        answer = self.answers.get(host, 200)
        self.calls.append({"url": url, "json": json, "auth": headers["Authorization"], "timeout": timeout, "redirects": allow_redirects})
        if isinstance(answer, Exception):
            raise answer
        response = requests.Response()
        response.status_code = answer
        return response

    def urls(self):
        return [call["url"] for call in self.calls]

    def paths(self, host="redbook.example"):
        return [url.split(host, 1)[1].split("/accounts/", 1)[1] for url in self.urls() if host in url]


@pytest.fixture
def sites(settings, monkeypatch):
    settings.NOTIFY_RECEIVERS = {"redbook": REDBOOK}
    fake = Sites()
    monkeypatch.setattr(notices.requests, "post", fake.post)
    return fake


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
    user = make_user()
    user.username, user.display_name, user.language = "Underhill", "Mr Underhill", "fr"
    user.save()
    assert [(n.app, n.sub, n.kind) for n in AppNotice.objects.all()] == [("redbook", str(user.pk), "account")]  # one for the save, not three
    assert notices.deliver() == (1, 0)
    (call,) = sites.calls
    assert call["url"] == f"https://redbook.example/api/argonauth/v1/accounts/{user.pk}"
    assert call["auth"] == "Bearer " + "r" * 64 and call["timeout"] == notices.TIMEOUT and call["redirects"] is False
    assert call["json"] == {
        "sub": str(user.pk), "preferred_username": "Underhill", "display_name": "Mr Underhill", "name": "Mr Underhill",
        "locale": "fr", "email": "frodo@example.com", "email_verified": True,
    }
    from allauth.idp.oidc.adapter import get_adapter

    assert call["json"] == get_adapter().get_claims("userinfo", user, None, ("openid", "profile", "email"))
    notice = AppNotice.objects.get()
    assert notice.done and notice.outcome == "200"
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1  # told once


def test_a_save_that_changes_nothing_the_sites_keep_tells_nobody(sites):
    user = make_user()
    user.last_login = timezone.now()
    user.save()
    assert not AppNotice.objects.exists()


def test_every_site_with_an_address_is_told_each_with_its_own_secret(sites, settings):
    settings.NOTIFY_RECEIVERS = {"redbook": REDBOOK, "gemp": GEMP}
    user = make_user()
    user.is_active = False
    user.save()
    notices.deliver()
    assert sorted((call["url"], call["auth"]) for call in sites.calls) == [
        (f"https://gemp.example/pc-account/accounts/{user.pk}/disabled", "Bearer " + "g" * 64),
        (f"https://redbook.example/api/argonauth/v1/accounts/{user.pk}/disabled", "Bearer " + "r" * 64),
    ]
    assert all(call["json"] is None for call in sites.calls)


def test_switched_on_again_before_it_was_sent_is_not_told_as_switched_off(sites):
    user = make_user()
    user.is_active = False
    user.save()
    user.is_active = True
    user.save()
    notices.deliver()
    assert sites.calls == [] and "switched on again" in AppNotice.objects.get().outcome


def test_an_erasure_is_told_and_nothing_else_about_the_account_is(sites):
    user = make_user()
    user.display_name = "Soon Gone"
    user.save()
    with transaction.atomic():
        erasure.erase(user)
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/erased"]
    assert all(call["json"] is None for call in sites.calls)  # no name or address goes with it
    assert not AppNotice.objects.filter(done__isnull=True).exists()


def test_an_admins_delete_is_told_as_an_erasure_though_the_account_is_gone(sites):
    from accounts.admin_actions import delete_account

    user = make_user()
    sub = str(user.pk)
    delete_account(user)
    assert not User.objects.filter(pk=sub).exists()
    notices.deliver()
    assert sites.paths() == [f"{sub}/erased"]


def test_signing_an_account_out_of_everything_is_told(sites):
    user = make_user()
    with transaction.atomic():
        signout.everywhere(user)
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/signed-out"]


def test_a_new_password_is_told_whoever_set_it(sites):
    user = make_user()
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

    user = make_user()
    replace_email(user, "new@example.com", by="admin", reason="Mailbox lost")
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/signed-out", str(user.pk)]
    assert sites.calls[-1]["json"]["email"] == "new@example.com"


def test_a_link_made_or_removed_is_told_without_saying_which(sites):
    from links.models import Link
    from links.services import create_link

    user = make_user()
    create_link(user=user, system="gemp", external_id="900001", external_name="Frodo", proof="password", linked_by="gemp")
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/links"] and sites.calls[0]["json"] is None
    Link.objects.filter(user=user).delete()
    notices.deliver()
    assert sites.paths() == [f"{user.pk}/links"] * 2


def test_a_change_that_is_rolled_back_tells_nobody(sites):
    user = make_user()
    with pytest.raises(RuntimeError), transaction.atomic():
        user.display_name = "Never Was"
        user.save()
        raise RuntimeError
    assert not AppNotice.objects.exists()


def test_the_calls_are_made_as_soon_as_the_change_is_kept_and_not_before(sites, monkeypatch, django_capture_on_commit_callbacks):
    started = []
    monkeypatch.setattr(notices, "_soon", started.append)
    user = make_user()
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
    user = make_user()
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


def test_the_thread_that_makes_the_calls_sends_them_and_survives_a_failure(sites, monkeypatch):
    import threading

    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    ran = []
    monkeypatch.setattr(threading.Thread, "start", lambda self: ran.append(self) or self.run())
    monkeypatch.setattr(notices.connection, "close", lambda: None)  # the test's own connection
    notices._soon(str(user.pk))
    assert sites.paths() == [f"{user.pk}/signed-out"] and ran[0].daemon
    monkeypatch.setattr(notices, "deliver", lambda sub=None: 1 / 0)
    notices._soon(str(user.pk))  # logged, not raised


# --- What each answer leads to -------------------------------------------------

@pytest.mark.parametrize("answer", [500, 502, 503, 429, requests.ConnectionError("refused"), requests.Timeout("slow")])
def test_a_site_that_does_not_answer_is_tried_again_later_and_later(sites, answer):
    user = make_user()
    notices.note(user, notices.DISABLED)
    User.objects.filter(pk=user.pk).update(is_active=False)
    sites.answers["redbook.example"] = answer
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
    assert len(sites.calls) == 9 and AppNotice.objects.get().attempts == 9
    sites.answers.clear()
    assert notices.deliver() == (1, 0) and AppNotice.objects.get().outcome == "200"


def test_after_a_week_it_is_given_up_and_the_admins_hear_of_it(sites, caplog):
    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    sites.answers["redbook.example"] = 503
    later(days=7, seconds=1)
    with caplog.at_level(logging.ERROR, logger="accounts.notices"):
        assert notices.deliver() == (1, 0)
    notice = AppNotice.objects.get()
    assert notice.done and notice.outcome == "given up: 503"
    assert "could not be told 'signed-out'" in caplog.text and str(user.pk) in caplog.text
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1


def test_a_refusal_is_not_sent_again_and_the_admins_hear_of_it(sites, caplog):
    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    sites.answers["redbook.example"] = 401
    with caplog.at_level(logging.ERROR, logger="accounts.notices"):
        assert notices.deliver() == (1, 0)
    assert AppNotice.objects.get().outcome == "401: refused" and "HTTP 401" in caplog.text
    assert "r" * 64 not in caplog.text  # the secret is never logged
    later(days=1)
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1


def test_errors_from_here_reach_the_admins_mail(settings):
    assert "mail_admins" in settings.LOGGING["loggers"]["accounts.notices"]["handlers"]


@pytest.mark.parametrize("kind,level", [("links", logging.INFO), ("password", logging.INFO), ("signed-out", logging.INFO),
                                        ("erased", logging.WARNING), ("disabled", logging.WARNING), ("account", logging.WARNING)])
def test_a_call_the_site_has_not_built_is_left_alone(sites, caplog, kind, level):
    """404 on one of the optional calls is a site that has not built it; on one of the
    three every site takes, it is a wrong address, and is said louder."""
    user = make_user()
    notices.note(user, kind)
    User.objects.filter(pk=user.pk).update(is_active=False)
    sites.answers["redbook.example"] = 404
    with caplog.at_level(logging.INFO, logger="accounts.notices"):
        assert notices.deliver() == (1, 0)
    assert AppNotice.objects.get().outcome.startswith("404: redbook does not take this call")
    assert [record.levelno for record in caplog.records] == [level]
    later(days=1)
    assert notices.deliver() == (0, 0) and len(sites.calls) == 1


def test_one_accounts_calls_keep_their_order_and_another_accounts_do_not_wait(sites):
    frodo, sam = make_user(), make_user("sam", "Samwise")
    notices.note(frodo, notices.SIGNED_OUT)
    notices.note(frodo, notices.PASSWORD)
    sites.answers["redbook.example"] = 503
    assert notices.deliver() == (0, 1)
    assert sites.paths() == [f"{frodo.pk}/signed-out"]  # the second waits behind the first
    sites.answers.clear()
    notices.note(sam, notices.LINKS)
    assert notices.deliver() == (1, 1)  # Sam's goes; Frodo's second still waits behind his first, which is not due
    assert sites.paths() == [f"{frodo.pk}/signed-out", f"{sam.pk}/links"]
    later(seconds=61)
    assert notices.deliver() == (2, 0)
    assert sites.paths()[2:] == [f"{frodo.pk}/signed-out", f"{frodo.pk}/password"]


def test_one_site_being_down_does_not_keep_another_from_being_told(sites, settings):
    settings.NOTIFY_RECEIVERS = {"redbook": REDBOOK, "gemp": GEMP}
    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    sites.answers["gemp.example"] = requests.ConnectionError()
    assert notices.deliver() == (1, 1)
    assert AppNotice.objects.get(app="redbook").done and not AppNotice.objects.get(app="gemp").done


def test_a_notice_being_sent_is_spoken_for(sites):
    """The thread started by the change and the cron job never both send one."""
    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    notice = AppNotice.objects.get()
    assert notices._take(notice) and not notices._take(notice)
    assert notices.deliver() == (0, 0) and sites.calls == []
    later(seconds=notices.LEASE + 1)  # whoever took it died: it comes round again
    assert notices.deliver() == (1, 0)


def test_a_site_whose_address_was_taken_out_is_no_longer_called(sites, settings):
    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    settings.NOTIFY_RECEIVERS = {}
    assert notices.deliver() == (1, 0) and sites.calls == []


# --- The jobs and the settings -------------------------------------------------

def test_the_cron_job_sends_what_is_due_and_says_so(sites, capsys):
    call_command("send_notices")
    assert capsys.readouterr().out == ""  # nothing to do: nothing in the cron log
    user = make_user()
    notices.note(user, notices.SIGNED_OUT)
    call_command("send_notices")
    assert "1 finished, 0 still to send" in capsys.readouterr().out and len(sites.calls) == 1


def test_housekeeping_forgets_what_was_told_a_month_ago_and_keeps_what_is_still_to_tell(sites):
    user = make_user()
    for _ in range(3):
        notices.note(user, notices.SIGNED_OUT)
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
    for half in ({"ARGONAUTH_NOTIFY_URL_GEMP": "https://gemp.example/x"}, {"ARGONAUTH_NOTIFY_SECRET_GEMP": "s" * 64}):
        refused = _receivers(**half)
        assert refused.returncode and "go together" in refused.stderr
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


def test_the_examples_the_compose_file_and_cron_all_carry_it():
    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    for site in ("GEMP", "REDBOOK", "WIKI", "FORUM"):
        for name in (f"ARGONAUTH_NOTIFY_URL_{site}", f"ARGONAUTH_NOTIFY_SECRET_{site}"):
            assert f"{name}: ${{{name}:-}}" in compose
    for example in (".env.prod.example", ".env.local.example"):
        text = (REPO / "docker" / example).read_text()
        assert "ARGONAUTH_NOTIFY_URL_REDBOOK" in text and "ARGONAUTH_NOTIFY_SECRET_REDBOOK" in text
        assert "lotrtcgpc.net/api" not in text  # no example calls a live site
    cron = (REPO / "deploy" / "install-cron.sh").read_text()
    assert "*/5 * * * *  root  docker exec $APP python manage.py send_notices >> $LOG 2>&1" in cron
