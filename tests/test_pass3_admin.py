"""The third audit pass, the admin: Decision 9 (the admin's remedies sign the person out),
Q-14, Q-15, Q-16, Q-18, U2-16, U3-07, U3-08, U3-12, the open request after a rename, and
the admin's headings. Through the admin's pages, as an admin uses them."""
import pytest
from django.core import mail
from django.test import Client as Browser

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from accounts.models import AccountEvent, ReservedName, User
from tests.helpers import PASSWORD, make_client, make_user, sign_in_app, userinfo
from tests.test_hardening import staff_browser

pytestmark = pytest.mark.django_db


def _lines(user, kind):
    return list(AccountEvent.objects.filter(user=user, kind=kind).values_list("detail", flat=True))


def _signed_in(browser):
    response = browser.get("/accounts/email/")
    return response.status_code == 200


def _hijacked(frodo):
    """frodo with a Discord-like login someone else signed in through."""
    login = SocialAccount.objects.create(user=frodo, provider="dummy", uid="frodo-hijacked")
    hijacker = Browser()
    page = hijacker.post("/accounts/dummy/login/?process=login")
    hijacker.post(page["Location"], {"username": "x", "id": "frodo-hijacked"})
    assert _signed_in(hijacker)
    return login, hijacker


# --- Decision 9: Remove Connected Login and Replace Email Address sign the person out ----------------

def test_removing_a_login_signs_everyone_out_and_says_so_in_the_log_and_the_mail():
    frodo = make_user()
    make_client()
    login, hijacker = _hijacked(frodo)
    owner = Browser()
    owner.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    token = sign_in_app(frodo)["access_token"]
    assert userinfo(token).status_code == 200
    admin = staff_browser()
    mail.outbox.clear()

    response = admin.post(f"/admin/accounts/user/{frodo.pk}/remove-login/", {"account": str(login.pk), "reason": "Hijacked"}, follow=True)

    assert not SocialAccount.objects.filter(pk=login.pk).exists()
    assert not _signed_in(hijacker) and not _signed_in(owner)
    assert userinfo(token).status_code == 401
    [line] = _lines(frodo, "login_removed_by_admin")
    assert line.startswith("admin:root. Reason: Hijacked.") and "Signed out everywhere." in line
    assert "signed out on every device" in mail.outbox[-1].body
    # The result line starts with a fixed word, so the username keeps its own case (U3-12)
    assert "Connected login removed from frodo. They have been signed out everywhere" in response.content.decode()
    assert _signed_in(admin)  # the admin is not signed out


def test_replacing_the_address_signs_everyone_out_and_says_so():
    frodo = make_user()
    elsewhere = Browser()
    elsewhere.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    mail.outbox.clear()
    staff_browser().post(f"/admin/accounts/user/{frodo.pk}/replace-email/", {"email": "frodo-new@example.com", "reason": "Mailbox gone"})
    assert EmailAddress.objects.get(user=frodo).email == "frodo-new@example.com"
    assert not _signed_in(elsewhere)
    assert "Signed out everywhere." in _lines(frodo, "email_replaced_by_admin")[0]
    assert sorted(m.to[0] for m in mail.outbox) == ["frodo-new@example.com", "frodo@example.com"]
    assert all("signed out on every device" in m.body for m in mail.outbox)


@pytest.mark.django_db(transaction=True)
def test_no_remedy_stands_without_its_sign_out(monkeypatch):
    from accounts import signout

    frodo = make_user()
    login = SocialAccount.objects.create(user=frodo, provider="dummy", uid="frodo-x")
    admin = staff_browser()
    admin.raise_request_exception = False

    def broken(user):
        raise RuntimeError("sign-out failed")

    monkeypatch.setattr(signout, "everywhere", broken)
    admin.post(f"/admin/accounts/user/{frodo.pk}/remove-login/", {"account": str(login.pk), "reason": "r"})
    admin.post(f"/admin/accounts/user/{frodo.pk}/replace-email/", {"email": "n@example.com", "reason": "r"})
    assert SocialAccount.objects.filter(pk=login.pk).exists()
    assert EmailAddress.objects.get(user=frodo).email == "frodo@example.com"
    assert not AccountEvent.objects.filter(user=frodo, kind__endswith="_by_admin").exists()


def test_remove_two_factor_says_it_signs_nobody_out():
    from tests.test_mod_queue import with_two_factor

    frodo = make_user()
    with_two_factor(frodo)
    admin = staff_browser()
    page = admin.get(f"/admin/accounts/user/{frodo.pk}/remove-two-factor/").content.decode()
    assert "This signs nobody out" in page
    response = admin.post(f"/admin/accounts/user/{frodo.pk}/remove-two-factor/", {"reason": "Lost phone"}, follow=True)
    assert "Nobody was signed out." in response.content.decode()


# --- Q-14: the reason is never cut off the line ----------------------------------------------------------

def test_every_admin_line_keeps_the_reason_with_long_addresses():
    long_old = "a" * 60 + "@" + "b" * 60 + ".example.org"
    long_new = "c" * 60 + "@" + "d" * 60 + ".example.net"
    frodo = make_user()
    EmailAddress.objects.create(user=frodo, email=long_old, verified=True)
    admin = staff_browser()
    reason = "Mailbox closed; proved by a GEMP message from FrodoAlt, ticket 1234 " + "x" * 120
    admin.post(f"/admin/accounts/user/{frodo.pk}/replace-email/", {"email": long_new, "reason": reason})
    [line] = _lines(frodo, "email_replaced_by_admin")
    assert reason in line and long_old in line and long_new in line


# --- Q-15 (a): the admin's set-password form is one transaction -------------------------------------------

@pytest.mark.django_db(transaction=True)
def test_a_password_set_by_an_admin_is_never_left_unlogged(monkeypatch):
    frodo = make_user()
    admin = staff_browser()
    admin.raise_request_exception = False
    before = User.objects.get(pk=frodo.pk).password
    real = AccountEvent.objects.create

    def refuse(**kwargs):
        if kwargs.get("kind") == "password_set_by_admin":
            raise RuntimeError("account log unavailable")
        return real(**kwargs)

    monkeypatch.setattr(AccountEvent.objects, "create", refuse)
    mail.outbox.clear()
    admin.post(f"/admin/accounts/user/{frodo.pk}/password/",
               {"usable_password": "true", "password1": "another long passphrase", "password2": "another long passphrase"})
    assert User.objects.get(pk=frodo.pk).password == before
    assert not mail.outbox


def test_a_password_set_by_an_admin_is_logged_and_mailed():
    frodo = make_user()
    mail.outbox.clear()
    staff_browser().post(f"/admin/accounts/user/{frodo.pk}/password/",
                         {"usable_password": "true", "password1": "another long passphrase", "password2": "another long passphrase"})
    frodo.refresh_from_db()
    assert frodo.check_password("another long passphrase")
    assert _lines(frodo, "password_set_by_admin") == ["admin:root"]
    assert mail.outbox[-1].to == ["frodo@example.com"]


# --- Q-15 (b): the admin's own password change is the site's Change Password page -------------------------

def test_the_admins_own_password_change_is_the_sites_page():
    admin = staff_browser()
    for url in ("/admin/password_change/", "/admin/password_change/done/"):
        response = admin.get(url)
        assert response.status_code == 302 and response["Location"] == "/accounts/password/change/", url
    from django.urls import reverse

    assert admin.get(reverse("admin:password_change"))["Location"] == "/accounts/password/change/"


# --- U2-16: password sign-in is not switched off on an account with no other way in --------------------------

def test_password_sign_in_is_not_switched_off_where_it_is_the_only_way_in():
    frodo = make_user()
    admin = staff_browser()
    url = f"/admin/accounts/user/{frodo.pk}/password/"
    assert "has no connected login" in admin.get(url).content.decode()
    mail.outbox.clear()
    page = admin.post(url, {"usable_password": "false", "unset-password": "1"}).content.decode()
    frodo.refresh_from_db()
    assert frodo.has_usable_password() and not mail.outbox
    assert "can&#x27;t be switched off here" in page or "can't be switched off here" in page
    assert not _lines(frodo, "password_disabled_by_admin")


def test_password_sign_in_can_be_switched_off_where_there_is_a_connected_login():
    frodo = make_user()
    SocialAccount.objects.create(user=frodo, provider="dummy", uid="frodo-d")
    admin = staff_browser()
    admin.post(f"/admin/accounts/user/{frodo.pk}/password/", {"usable_password": "false", "unset-password": "1"})
    frodo.refresh_from_db()
    assert not frodo.has_usable_password()
    assert _lines(frodo, "password_disabled_by_admin") == ["admin:root"]


# --- Q-16: holds on old names change only through Release This Name ----------------------------------------

def _held(admin, frodo):
    admin.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "FrodoB", "reason": "asked"})
    return ReservedName.objects.get(name="frodo")


def test_a_hold_cannot_be_edited_moved_or_deleted_from_its_page():
    frodo, sam = make_user(), make_user("sam")
    admin = staff_browser()
    hold = _held(admin, frodo)
    assert admin.get(f"/admin/accounts/reservedname/{hold.pk}/change/").status_code == 200  # to look at
    response = admin.post(f"/admin/accounts/reservedname/{hold.pk}/change/",
                          {"name": "frodo", "source": "held", "held_for": str(sam.pk), "_save": "Save"})
    assert response.status_code == 403
    assert admin.post(f"/admin/accounts/reservedname/{hold.pk}/delete/", {"post": "yes"}).status_code == 403
    assert admin.post("/admin/accounts/reservedname/add/", {"name": "x", "source": "fixed"}).status_code == 403
    hold.refresh_from_db()
    assert hold.held_for_id == frodo.pk


def test_releasing_a_hold_takes_a_reason_and_is_on_the_accounts_log():
    from django.contrib.admin.models import LogEntry

    frodo = make_user()
    admin = staff_browser()
    hold = _held(admin, frodo)
    url = f"/admin/accounts/reservedname/{hold.pk}/release/"
    assert "Release This Name" in admin.get(f"/admin/accounts/reservedname/{hold.pk}/change/").content.decode()
    assert admin.post(url, {"reason": "  "}).status_code == 200
    assert ReservedName.objects.filter(pk=hold.pk).exists()

    admin.post(url, {"reason": "Frodo asked to let a friend have it"})
    assert not ReservedName.objects.filter(pk=hold.pk).exists()
    [line] = _lines(frodo, "held_name_released_by_admin")
    assert line.startswith("admin:root. Reason: Frodo asked to let a friend have it.") and "frodo" in line
    assert "Frodo asked" in LogEntry.objects.filter(object_id=str(frodo.pk)).latest("action_time").change_message
    # Now anyone may take it
    assert Browser().post("/accounts/signup/", {"username": "frodo", "email": "f2@example.com", "display_name": "F",
                                                "password1": PASSWORD, "password2": PASSWORD}).status_code == 302


def test_a_fixed_word_is_not_released_from_the_admin():
    word = ReservedName.objects.create(name="moderator", source=ReservedName.FIXED)
    admin = staff_browser()
    admin.post(f"/admin/accounts/reservedname/{word.pk}/release/", {"reason": "why not"})
    assert ReservedName.objects.filter(pk=word.pk).exists()


# --- U3-07: Delete works for an account with no links, and is cleaned up like an erasure ---------------------

def test_an_account_with_no_links_is_deleted_with_its_sessions_and_in_the_admins_history():
    from django.contrib.admin.models import DELETION, LogEntry

    from accounts import username_requests
    from modqueue.models import Item

    made = make_user("made_here")
    elsewhere = Browser()
    elsewhere.post("/accounts/login/", {"login": "made_here", "password": PASSWORD})
    assert _signed_in(elsewhere)
    username_requests.request_change(made, "MadeThere", "typo")
    admin = staff_browser()
    page = admin.get(f"/admin/accounts/user/{made.pk}/delete/").content.decode()
    assert "permission" not in page
    admin.post(f"/admin/accounts/user/{made.pk}/delete/", {"post": "yes", "reason": "Asked to"})
    assert not User.objects.filter(pk=made.pk).exists()
    assert not _signed_in(elsewhere)
    assert not Item.objects.exists()
    entry = LogEntry.objects.get(object_id=str(made.pk), action_flag=DELETION)
    assert entry.user.username == "root"


def test_several_accounts_with_no_links_are_deleted_from_the_list():
    a, b = make_user("aaa"), make_user("bbb")
    staff_browser().post("/admin/accounts/user/", {"action": "delete_selected", "_selected_action": [str(a.pk), str(b.pk)], "post": "yes", "reason": "Asked to"})
    assert not User.objects.filter(username__in=["aaa", "bbb"]).exists()


# --- An open username request after an admin renames the person ---------------------------------------------

def test_an_open_request_is_closed_when_an_admin_renames_the_person():
    from accounts import username_requests
    from modqueue import queue
    from modqueue.models import Item

    frodo = make_user()
    username_requests.request_change(frodo, "Underhill", "Travelling")
    item = Item.objects.get()
    admin = staff_browser()
    admin.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "FrodoB", "reason": "asked"})
    item.refresh_from_db()
    assert not item.is_open
    last = item.events.order_by("-pk").first()
    assert last.action == queue.SUPERSEDED and "admin:root changed the username from frodo to FrodoB" in last.note
    root = User.objects.get(username="root")
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        queue.decide(item, root, "approved")
    frodo.refresh_from_db()
    assert frodo.username == "FrodoB"
    # The queue says what happened, in a sentence
    assert "overtaken by another change" in admin.get("/moderation/?status=all").content.decode()


def test_approving_a_request_still_closes_it_as_approved():
    from accounts import username_requests
    from modqueue import queue
    from modqueue.models import Item

    frodo = make_user()
    root = make_user("root2", is_staff=True)
    username_requests.request_change(frodo, "Underhill", "Travelling")
    queue.decide(Item.objects.get(), root, "approved")
    frodo.refresh_from_db()
    assert frodo.username == "Underhill"
    assert list(Item.objects.get().events.values_list("action", flat=True)) == ["requested", "approved"]


# --- Q-18: nothing in the quoted note can be clicked -----------------------------------------------------------

def test_the_admins_mail_quotes_no_address_a_mail_program_could_link(django_capture_on_commit_callbacks):
    import re

    make_user()
    make_user("root", is_staff=True)
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    note = ("finish it at evil.com:8080/approve?item=1 or https://evil.example/x, auth.lotrtcgpc.net.evil.example?x=1, "
            "1.2.3.4:80, admin@evil.example, www.evil.example and evil。com")
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        browser.post("/username/", {"username": "FrodoB", "reason": note})
    [body] = [m.body for m in mail.outbox if "Mod Queue" in m.subject]
    quote = body[body.index("They wrote"):]
    assert "can't be clicked" in quote
    assert not re.search(r"\w[.。]\w", quote.split("\n", 1)[1].split("\n--\n")[0])
    assert "evil[.]com[:]8080" in quote and "https" not in quote and "[link removed]" in quote


# --- U3-08 / M3-06: the Account Log in sentences ----------------------------------------------------------------

def test_the_account_log_is_in_sentences_with_the_codes_beside_them():
    from accounts.event_words import sentence

    frodo = make_user()
    AccountEvent.objects.create(user=frodo, kind="login_removed_by_admin", detail="admin:root. Reason: r. Dummy (x).")
    AccountEvent.objects.create(user=frodo, kind="something_new", detail="")
    page = staff_browser().get(f"/admin/accounts/accountevent/?user__id__exact={frodo.pk}").content.decode()
    assert "root removed a connected login." in page and "login_removed_by_admin" in page  # the admin named (U4-09)
    assert sentence("something_new") == "something_new" and "something_new" in page


# --- U2-21: headings in Title Case, the dashboard in the site's words -------------------------------------------

def test_the_admins_headings_and_dashboard_are_in_the_sites_words():
    frodo = make_user()
    admin = staff_browser()
    assert "<h1>Select User To Change</h1>" in admin.get("/admin/accounts/user/").content.decode()
    dashboard = admin.get("/admin/").content.decode()
    for name in ("Account Log", "Connected Logins", "Sessions", "Link Log"):
        assert f">{name}<" in dashboard, name
    assert "Account events" not in dashboard and "Social accounts" not in dashboard
    assert "Two-Factor Authentication" in admin.get(f"/admin/accounts/user/{frodo.pk}/change/").content.decode()
