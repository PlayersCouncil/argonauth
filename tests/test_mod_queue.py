"""Username change requests and the moderation queue (Ketura, 2026-11-22)."""
import re

import pytest
from django.core import mail
from django.test import Client as Browser

from accounts.erasure import erase
from accounts.models import AccountEvent, ReservedName, User
from modqueue import queue
from modqueue.models import Event, Item

from .helpers import PASSWORD, make_client, make_user, sign_in_app, userinfo
from .test_hardening import run, signed_in, staff_browser

pytestmark = pytest.mark.django_db


def ask(browser, username="Strider", reason="It's what they call me in Bree."):
    return browser.post("/username/", {"username": username, "reason": reason})


def act(browser, item, action, note=""):
    return browser.post(f"/moderation/{item.pk}/", {"action": action, "note": note}, follow=True)


@pytest.fixture
def frodo():
    return make_user("frodo")


@pytest.fixture
def asked(frodo):
    """Frodo has asked to become Strider; the admins' inbox is emptied."""
    assert ask(signed_in(frodo)).status_code == 302
    mail.outbox.clear()
    return Item.objects.get()


# --- Asking ------------------------------------------------------------------

def test_profile_has_a_request_button_beside_the_username(frodo):
    body = signed_in(frodo).get("/").content.decode()
    assert re.search(r'<a class="button secondary" href="/username/">Request Username Change</a>', body)


def test_the_request_page_needs_sign_in(client):
    assert client.get("/username/")["Location"].startswith("/accounts/login/")


def test_asking_queues_an_item_and_changes_nothing(frodo):
    browser = signed_in(frodo)
    assert ask(browser).status_code == 302
    frodo.refresh_from_db()
    assert frodo.username == "frodo"
    item = Item.objects.get()
    assert (item.kind, item.status, item.subject) == ("username_change", "open", frodo)
    assert item.data == {"current": "frodo", "requested": "Strider"}
    event = item.events.get()
    assert (event.action, event.user, event.note) == ("requested", frodo, "It's what they call me in Bree.")
    # The profile and the request page both say it is waiting
    assert "waiting for an admin" in browser.get("/").content.decode()
    page = browser.get("/username/").content.decode()
    assert "Strider" in page and "Withdraw Request" in page and 'name="reason"' not in page


@pytest.mark.parametrize(
    "username, reason, says",
    [
        ("Strider", "", "This field is required"),
        ("", "because", "This field is required"),
        ("frodo", "because", "your username already"),
        ("Sam", "because", "taken"),
        ("sam", "because", "taken"),
        ("admin", "because", "reserved"),
        ("archive_frodo", "because", "reserved"),
        ("no spaces", "because", ""),
        ("ab", "because", ""),
    ],
)
def test_a_request_that_could_not_be_granted_is_refused_at_the_form(frodo, username, reason, says):
    make_user("Sam")
    run("import_reserved_names")
    response = ask(signed_in(frodo), username, reason)
    assert response.status_code == 200 and says in response.content.decode()
    assert not Item.objects.exists() and not mail.outbox


def test_only_one_request_at_a_time_and_it_can_be_withdrawn(frodo, asked):
    browser = signed_in(frodo)
    ask(browser, "Underhill")
    assert Item.objects.count() == 1
    assert browser.post("/username/", {"action": "withdraw"}).status_code == 302
    asked.refresh_from_db()
    assert asked.status == "addressed" and asked.events.last().action == "withdrawn"
    assert ask(browser, "Underhill").status_code == 302
    assert Item.objects.filter(status="open").count() == 1


def test_requests_are_limited_per_day(frodo):
    browser = signed_in(frodo)
    for n in range(3):
        assert ask(browser, f"Name{n}").status_code == 302
        browser.post("/username/", {"action": "withdraw"})
    ask(browser, "Name4")
    assert Item.objects.count() == 3


# --- Telling the admins --------------------------------------------------------

def test_every_admin_is_emailed_about_a_new_item_and_nobody_else(frodo, django_capture_on_commit_callbacks):
    make_user("root", is_staff=True)
    make_user("gandalf", is_staff=True)
    make_user("gone", is_staff=True, is_active=False)
    with django_capture_on_commit_callbacks(execute=True):
        ask(signed_in(frodo))
    assert sorted(m.to[0] for m in mail.outbox) == ["gandalf@example.com", "root@example.com"]
    message = mail.outbox[0]
    assert message.subject == "[PC Account] Mod Queue: frodo asks to become Strider"
    assert "It's what they call me in Bree." in message.body
    assert f"/moderation/?item={Item.objects.get().pk}" in message.body


# --- The queue ---------------------------------------------------------------

def test_the_queue_is_for_staff_with_two_factor(client, frodo):
    assert client.get("/moderation/")["Location"].startswith("/accounts/login/")
    assert signed_in(frodo).get("/moderation/").status_code == 403
    root = make_user("root", is_staff=True)
    response = signed_in(root).get("/moderation/")
    assert response.status_code == 302 and response["Location"] == "/accounts/2fa/"
    assert signed_in(frodo).post("/moderation/1/", {"action": "address"}).status_code == 403


def test_staff_see_a_link_to_the_queue_with_the_number_waiting(asked):
    body = staff_browser().get("/").content.decode()
    assert re.search(r'href="/moderation/" class="queue-link">Mod Queue <span class="count">1</span></a>', body)
    assert 'href="/moderation/"' not in signed_in(asked.subject).get("/").content.decode()


def test_the_queue_lists_open_items_with_what_was_asked_and_why(asked):
    body = staff_browser().get("/moderation/").content.decode()
    assert "frodo asks to become Strider" in body and "It&#x27;s what they call me in Bree." in body
    for label in ("Approve", "Decline", "Add Note"):
        assert re.search(rf"<button[^>]*>{label}</button>", body), label
    # The person was promised an answer: no closing it without one (audit U-08)
    assert ">Reopen</button>" not in body and "Mark Addressed" not in body


def test_approving_changes_the_username_holds_the_old_one_and_tells_the_person(asked):
    make_client()
    frodo = asked.subject
    before = userinfo(sign_in_app(frodo)["access_token"]).json()
    browser = staff_browser()
    response = act(browser, asked, "approved", "Welcome, Strider.")
    assert "frodo is now Strider" in response.content.decode()

    frodo.refresh_from_db()
    assert frodo.username == "Strider" and frodo.username_changed_at
    asked.refresh_from_db()
    assert asked.status == "addressed"
    last = asked.events.last()
    assert (last.action, last.user.username, last.note) == ("approved", "root", "Welcome, Strider.")
    # The account log has it too, and apps get the new name with the same ID
    assert AccountEvent.objects.filter(user=frodo, kind="username_changed", detail="frodo -> Strider").exists()
    after = userinfo(sign_in_app(frodo)["access_token"]).json()
    assert after["sub"] == before["sub"] and after["preferred_username"] == "Strider"
    # The person is told, with the note
    message = mail.outbox[-1]
    assert message.to == ["frodo@example.com"] and "now Strider" in message.body and "Welcome, Strider." in message.body
    # Nobody else can take the old name for now; Strider could go back to it
    held = ReservedName.objects.get(name="frodo")
    assert held.source == "held" and held.held_for == frodo
    response = ask(signed_in(make_user("sam")), "Frodo", "mine now")
    assert response.status_code == 200 and b"in use recently" in response.content


def test_approving_a_name_taken_since_leaves_the_item_open_and_says_why(asked):
    make_user("strider")
    response = act(staff_browser(), asked, "approved")
    assert "That username is taken." in response.content.decode()
    asked.refresh_from_db()
    assert asked.status == "open" and asked.events.count() == 1
    assert User.objects.get(pk=asked.subject.pk).username == "frodo" and not mail.outbox


def test_declining_changes_nothing_and_tells_the_person_why(asked):
    act(staff_browser(), asked, "declined", "Too close to another player's name.")
    asked.refresh_from_db()
    assert asked.status == "addressed" and asked.events.last().action == "declined"
    assert User.objects.get(pk=asked.subject.pk).username == "frodo"
    message = mail.outbox[-1]
    assert message.to == ["frodo@example.com"]
    assert "declined" in message.body and "Too close to another player's name." in message.body
    # They may ask again
    assert ask(signed_in(asked.subject), "Underhill").status_code == 302


def test_a_username_request_cannot_be_closed_without_an_answer(asked):
    browser = staff_browser()
    page = act(browser, asked, "address", "Sorted out on Discord.").content.decode()
    asked.refresh_from_db()
    assert asked.status == "open" and "needs a decision" in page and not mail.outbox[1:]
    # Declining asks first, since it emails the person
    assert re.search(r'<button[^>]*value="declined"[^>]*data-confirm="Decline this request\?', browser.get("/moderation/").content.decode())


def test_another_kind_of_item_can_simply_be_marked_addressed(frodo):
    from modqueue import queue

    item = queue.add("something-else", frodo, "A thing to look at")
    browser = staff_browser()
    assert ">Mark Addressed</button>" in browser.get("/moderation/").content.decode()
    act(browser, item, "address", "Looked at.")
    item.refresh_from_db()
    assert item.status == "addressed"


def test_an_addressed_item_stays_findable_and_can_be_reopened(asked):
    browser = staff_browser()
    act(browser, asked, "declined", "Sorted out on Discord.")
    assert "frodo asks to become Strider" not in browser.get("/moderation/").content.decode()
    for query in ("?status=addressed", "?status=all", "?status=all&q=discord", f"?item={asked.pk}"):
        body = browser.get("/moderation/" + query).content.decode()
        assert "frodo asks to become Strider" in body and "Sorted out on Discord." in body, query
        assert ">Reopen</button>" in body and ">Approve</button>" not in body
    assert "frodo asks to become Strider" not in browser.get("/moderation/?status=all&q=mordor").content.decode()

    act(browser, asked, "reopen")
    asked.refresh_from_db()
    assert asked.status == "open"
    assert [e.action for e in asked.events.all()] == ["requested", "declined", "reopened"]
    assert ">Approve</button>" in browser.get("/moderation/").content.decode()


def test_notes_are_kept_with_who_wrote_them_and_an_empty_one_is_not(asked):
    browser = staff_browser()
    assert "Write the note first." in act(browser, asked, "note", "  ").content.decode()
    act(browser, asked, "note", "Asked them on Discord which spelling.")
    event = asked.events.last()
    assert (event.action, event.user.username, event.note) == ("note", "root", "Asked them on Discord which spelling.")
    asked.refresh_from_db()
    assert asked.status == "open"


def test_a_decision_cannot_be_made_twice(asked):
    browser = staff_browser()
    act(browser, asked, "declined")
    response = act(browser, asked, "approved")
    assert "can&#x27;t be done to this item any more" in response.content.decode()
    assert User.objects.get(pk=asked.subject.pk).username == "frodo"


def test_erasing_an_account_removes_its_queue_items(asked):
    erase(asked.subject)
    assert not Item.objects.exists() and not Event.objects.exists()


def test_the_queue_survives_a_failing_mail_server(frodo, monkeypatch, django_capture_on_commit_callbacks):
    make_user("root", is_staff=True)

    def broken(*args, **kwargs):
        raise OSError("mail server is down")

    monkeypatch.setattr(queue, "send_mail", broken)
    with django_capture_on_commit_callbacks(execute=True):
        assert ask(signed_in(frodo)).status_code == 302
    assert Item.objects.filter(status="open").count() == 1


# --- Without JavaScript --------------------------------------------------------

def test_every_page_carries_the_no_javascript_block(client, frodo):
    for body in (client.get("/accounts/login/").content.decode(), signed_in(frodo).get("/").content.decode()):
        assert re.search(r'<noscript><link rel="stylesheet" href="/static/nojs\.css"></noscript>', body)
        assert re.search(r'<noscript>\s*<div class="nojs">', body)
        # Nothing behaves differently without script: no fallback buttons anywhere
        assert len(re.findall(r"<noscript>", body)) == 2


# --- Removing someone's two-factor for them (Ketura, 2026-11-22) -------------------

def with_two_factor(user):
    from allauth.mfa.models import Authenticator
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
    from allauth.mfa.totp.internal.auth import TOTP

    TOTP.activate(user, "JBSWY3DPEHPK3PXP")
    RecoveryCodes.activate(user)
    assert Authenticator.objects.filter(user=user).count() == 2
    return user


def test_an_admin_removes_two_factor_only_with_a_reason(frodo):
    from django.contrib.admin.models import LogEntry

    from accounts import two_factor

    with_two_factor(frodo)
    browser = staff_browser()
    page = browser.get(f"/admin/accounts/user/{frodo.pk}/change/").content.decode()
    assert f"/admin/accounts/user/{frodo.pk}/remove-two-factor/" in page
    url = f"/admin/accounts/user/{frodo.pk}/remove-two-factor/"
    assert "password_accepted" in browser.get(url).content.decode()  # what to check first

    assert browser.post(url, {"reason": "  "}).status_code == 200
    assert two_factor.is_on(frodo) and not mail.outbox

    response = browser.post(url, {"reason": "Lost phone; replied from frodo@example.com"}, follow=True)
    assert "Two-factor authentication removed from frodo" in response.content.decode()
    assert not two_factor.is_on(frodo)
    event = AccountEvent.objects.get(user=frodo, kind="two_factor_removed_by_admin")
    assert event.detail == "admin:root: Lost phone; replied from frodo@example.com"
    assert "Lost phone" in LogEntry.objects.filter(object_id=str(frodo.pk)).latest("action_time").change_message
    message = mail.outbox[-1]
    assert message.to == ["frodo@example.com"] and "removed two-factor authentication" in message.body
    # Password alone now signs in
    assert Browser().post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"] == "/"
    # Nothing left to remove: no button, and the page sends back
    assert "remove-two-factor" not in browser.get(f"/admin/accounts/user/{frodo.pk}/change/").content.decode()
    assert browser.get(url).status_code == 302


def test_members_cannot_reach_the_removal_page(frodo):
    with_two_factor(frodo)
    sam = make_user("sam")
    response = signed_in(sam).post(f"/admin/accounts/user/{frodo.pk}/remove-two-factor/", {"reason": "x"})
    assert response.status_code in (302, 403)
    from accounts import two_factor

    assert two_factor.is_on(frodo)


def test_the_command_removes_two_factor_when_no_admin_can(frodo):
    from django.core.management.base import CommandError

    from accounts import two_factor

    with pytest.raises(CommandError):
        run("remove_two_factor", "frodo", "--reason", "x", "--yes")  # none to remove
    with_two_factor(frodo)
    out = run("remove_two_factor", "frodo@example.com", "--reason", "Every admin locked out", "--yes")
    assert "Removed two-factor sign-in from frodo" in out and not two_factor.is_on(frodo)
    assert AccountEvent.objects.get(kind="two_factor_removed_by_admin").detail == "command line: Every admin locked out"


def test_the_right_password_is_logged_before_the_second_step(frodo):
    """What an admin looks for before removing two-factor: the password was right, the sign-in never finished."""
    with_two_factor(frodo)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": "frodo", "password": "wrong"}).status_code == 200
    events = AccountEvent.objects.filter(user=frodo).exclude(kind__startswith="two_factor").order_by("pk")
    assert list(events.values_list("kind", flat=True)) == ["wrong_password"]  # since the audit: tests/test_audit_deploy.py
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"] == "/accounts/2fa/authenticate/"
    assert list(events.values_list("kind", flat=True)) == ["wrong_password", "password_accepted"]


def test_admin_finds_a_person_by_a_linked_gemp_name_or_a_second_email(frodo):
    from allauth.account.models import EmailAddress

    from links.models import Link

    Link.objects.create(user=frodo, system="gemp", external_id="77", external_name="RingBearer", proof="created", linked_by="gemp")
    Link.objects.create(user=frodo, system="gemp", external_id="78", external_name="RingBearer2", proof="created", linked_by="gemp")
    EmailAddress.objects.create(user=frodo, email="underhill@example.com", verified=True, primary=False)
    browser = staff_browser()
    for q in ("ringbearer", "underhill@example.com", "frodo"):
        body = browser.get("/admin/accounts/user/?q=" + q).content.decode()
        assert body.count("frodo@example.com") == 1, q


def test_the_admin_wears_the_site_header_with_the_way_back_in_the_same_slot():
    browser = staff_browser()
    site = browser.get("/").content.decode()
    admin = browser.get("/admin/").content.decode()
    slot = r'<span class="dot" aria-hidden="true">&middot;</span>\s*<a href="%s">%s</a>\s*<span class="dot"'
    assert re.search(slot % ("/admin/", "Admin Dashboard"), site) and "Main Site" not in site
    assert re.search(slot % ("/", "Main Site"), admin) and "Admin Dashboard</a>" not in admin
    for sheet in ("tokens.css", "bars.css", "argonauth-admin.css"):
        assert f"/static/{sheet}" in admin
    assert "dark_mode.css" not in admin and 'id="header"' not in admin
    assert 'class="foot"' in admin


def test_the_lockout_window_can_only_be_shortened_on_a_dev_machine():
    from .test_settings import PROD, load

    refused = load({**PROD, "ARGONAUTH_LOCKOUT_SECONDS": "20"})
    assert refused.returncode != 0 and "ARGONAUTH_LOCKOUT_SECONDS is for local development only" in refused.stderr
    assert load({**PROD, "ARGONAUTH_LOCKOUT_SECONDS": "300"}).returncode == 0


def test_removing_two_factor_frees_a_browser_waiting_at_the_second_step(frodo):
    """Without accounts.middleware.StalePendingSignInMiddleware this is an endless redirect."""
    from accounts import two_factor

    with_two_factor(frodo)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"] == "/accounts/2fa/authenticate/"
    two_factor.remove(frodo, "admin:root", "lost phone")
    assert browser.get("/accounts/2fa/authenticate/")["Location"] == "/accounts/login/"
    assert browser.get("/accounts/login/").status_code == 200  # a form, not another redirect
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"] == "/"


def test_disabling_an_account_frees_a_browser_waiting_at_the_second_step(frodo):
    with_two_factor(frodo)
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    frodo.is_active = False
    frodo.save()
    assert browser.get("/accounts/2fa/authenticate/")["Location"] == "/accounts/login/"
    assert browser.get("/accounts/login/").status_code == 200


def test_enabling_an_account_again_does_not_revive_its_old_sessions(frodo):
    browser = signed_in(frodo)
    assert browser.get("/").status_code == 200
    frodo.is_active = False
    frodo.save()
    assert browser.get("/").status_code == 302
    frodo.is_active = True
    frodo.save()
    assert browser.get("/")["Location"].startswith("/accounts/login/")
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"] == "/"
