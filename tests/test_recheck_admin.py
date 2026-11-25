"""Second fix round, the admin (re-check 2026-11-24): whatever an admin does to an account is
recorded on that account (Ketura's Decision 4: S-12, S-13, S-14, D-09), and its neighbours
R-33, R-34, D-11 and the admin's title."""
import re
from pathlib import Path

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client as Browser

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount

from accounts.models import AccountEvent, User
from tests.helpers import PASSWORD, make_user
from tests.test_hardening import staff_browser

pytestmark = pytest.mark.django_db
CSS = Path(__file__).resolve().parent.parent / "app" / "static" / "argonauth-admin.css"


def _log(user, kind):
    return list(AccountEvent.objects.filter(user=user, kind=kind).values_list("detail", flat=True))


def _page(browser, user):
    return browser.get(f"/admin/accounts/user/{user.pk}/change/").content.decode()


# --- Replace Email Address (S-12) ---------------------------------------------------------------

def test_replace_email_makes_the_new_address_the_only_verified_one_and_tells_both():
    frodo = make_user()
    EmailAddress.objects.create(user=frodo, email="frodo.spare@example.com", verified=False, primary=False)
    browser = staff_browser()
    assert f"/admin/accounts/user/{frodo.pk}/replace-email/" in _page(browser, frodo)
    mail.outbox.clear()
    browser.post(f"/admin/accounts/user/{frodo.pk}/replace-email/",
                 {"email": "Frodo.New@Example.com", "reason": "Old mailbox closed; confirmed on Discord"})
    frodo.refresh_from_db()
    rows = list(EmailAddress.objects.filter(user=frodo).values_list("email", "verified", "primary"))
    assert rows == [("frodo.new@example.com", True, True)] and frodo.email == "frodo.new@example.com"
    [line] = _log(frodo, "email_replaced_by_admin")
    assert "admin:root" in line and "confirmed on Discord" in line and "frodo@example.com" in line
    told = sorted(m.to[0] for m in mail.outbox)
    assert told == ["frodo.new@example.com", "frodo@example.com"]
    assert all("replaced the email address" in m.body and "Argonauth" not in m.body for m in mail.outbox)
    # The new address works for what addresses are for: signing in by it
    assert Browser().post("/accounts/login/", {"login": "frodo.new@example.com", "password": PASSWORD}).status_code == 302


def test_replace_email_refuses_an_address_someone_else_has_verified_and_needs_a_reason():
    frodo, sam = make_user(), make_user("sam")
    browser = staff_browser()
    url = f"/admin/accounts/user/{frodo.pk}/replace-email/"
    page = browser.post(url, {"email": "SAM@example.com", "reason": "x"}).content.decode()
    assert "verified on another account (sam)" in page
    browser.post(url, {"email": "new@example.com", "reason": ""})
    assert EmailAddress.objects.get(user=frodo).email == "frodo@example.com"
    assert EmailAddress.objects.get(user=sam).verified and not _log(frodo, "email_replaced_by_admin")


def test_the_address_pages_stay_look_only():
    frodo = make_user()
    address = EmailAddress.objects.get(user=frodo)
    browser = staff_browser()
    response = browser.post(f"/admin/account/emailaddress/{address.pk}/change/", {"email": "x@example.com", "verified": "on"})
    assert response.status_code == 403


# --- Remove Connected Login (S-12) ------------------------------------------------------------------

def test_remove_connected_login_removes_it_logs_it_and_tells_the_person():
    frodo = make_user()
    discord = SocialAccount.objects.create(user=frodo, provider="discord", uid="1234")
    browser = staff_browser()
    assert f"/admin/accounts/user/{frodo.pk}/remove-login/" in _page(browser, frodo)
    mail.outbox.clear()
    browser.post(f"/admin/accounts/user/{frodo.pk}/remove-login/", {"account": str(discord.pk), "reason": "Hijacked"})
    assert not SocialAccount.objects.filter(user=frodo).exists()
    [line] = _log(frodo, "login_removed_by_admin")
    assert "admin:root" in line and "1234" in line and "Hijacked" in line
    assert mail.outbox[-1].to == ["frodo@example.com"] and "can no longer be used to sign in" in mail.outbox[-1].body


def test_remove_connected_login_refuses_to_leave_no_way_in():
    frodo = make_user()
    frodo.set_unusable_password()
    frodo.save()
    discord = SocialAccount.objects.create(user=frodo, provider="discord", uid="1234")
    browser = staff_browser()
    mail.outbox.clear()
    page = browser.post(f"/admin/accounts/user/{frodo.pk}/remove-login/", {"account": str(discord.pk), "reason": "x"}).content.decode()
    assert "only way to sign in" in page and "password first" in page
    assert SocialAccount.objects.filter(user=frodo).exists() and not mail.outbox
    # With a second login, the first can go
    google = SocialAccount.objects.create(user=frodo, provider="google", uid="g1")
    browser.post(f"/admin/accounts/user/{frodo.pk}/remove-login/", {"account": str(discord.pk), "reason": "x"})
    assert list(SocialAccount.objects.filter(user=frodo)) == [google]


def test_no_remove_login_button_without_a_login():
    frodo = make_user()
    assert "/remove-login/" not in _page(staff_browser(), frodo)


# --- Change Username (S-13) -------------------------------------------------------------------------

def test_the_username_box_no_longer_renames():
    frodo = make_user()
    browser = staff_browser()
    browser.post(f"/admin/accounts/user/{frodo.pk}/change/",
                 {"username": "frodo2", "display_name": "Frodo", "language": "en", "is_active": "on", "_save": "Save"})
    frodo.refresh_from_db()
    assert frodo.username == "frodo"


def test_change_username_holds_the_old_name_logs_and_mails():
    from accounts.reserved import check_username_available

    frodo = make_user()
    browser = staff_browser()
    assert f"/admin/accounts/user/{frodo.pk}/change-username/" in _page(browser, frodo)
    mail.outbox.clear()
    browser.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "FrodoB", "reason": "Asked on Discord"})
    frodo.refresh_from_db()
    assert frodo.username == "FrodoB" and frodo.username_changed_at
    with pytest.raises(ValidationError):
        check_username_available("frodo")  # held, as after an approved request
    [line] = _log(frodo, "username_changed_by_admin")
    assert "admin:root" in line and "frodo -> FrodoB" in line and "Asked on Discord" in line
    assert "it is now FrodoB (it was frodo)" in mail.outbox[-1].body


def test_change_username_refuses_a_taken_name_and_needs_a_reason():
    frodo = make_user()
    make_user("sam")
    browser = staff_browser()
    url = f"/admin/accounts/user/{frodo.pk}/change-username/"
    assert "taken" in browser.post(url, {"username": "Sam", "reason": "x"}).content.decode()
    browser.post(url, {"username": "Frodo9", "reason": ""})
    frodo.refresh_from_db()
    assert frodo.username == "frodo"


def test_an_approved_request_names_the_admin_in_the_account_log():
    from accounts import username_requests
    from modqueue import queue

    frodo = make_user()
    admin = make_user("root", is_staff=True)
    item = username_requests.request_change(frodo, "FrodoB", "typo")
    queue.decide(item, admin, "approved")
    [line] = _log(frodo, "username_request_approved")
    assert "admin:root" in line


# --- The password form (S-14) -----------------------------------------------------------------------

def test_switching_password_sign_in_off_is_recorded_and_mailed_as_that():
    frodo = make_user()
    # Only for an account with another way in (audit U2-16: refused without one)
    from allauth.socialaccount.models import SocialAccount

    SocialAccount.objects.create(user=frodo, provider="discord", uid="frodo-discord")
    browser = staff_browser()
    mail.outbox.clear()
    browser.post(f"/admin/accounts/user/{frodo.pk}/password/", {"usable_password": "false", "unset-password": "1"})
    frodo.refresh_from_db()
    assert not frodo.has_usable_password()
    assert _log(frodo, "password_disabled_by_admin") == ["admin:root"] and not _log(frodo, "password_set_by_admin")
    body = mail.outbox[-1].body
    assert "switched off password sign-in" in body and "set a new password" not in body


def test_setting_a_password_is_still_recorded_as_set():
    frodo = make_user()
    browser = staff_browser()
    browser.post(f"/admin/accounts/user/{frodo.pk}/password/",
                 {"usable_password": "true", "password1": "another long passphrase", "password2": "another long passphrase"})
    assert _log(frodo, "password_set_by_admin") == ["admin:root"]
    assert "set a new password" in mail.outbox[-1].body


# --- The user form itself ---------------------------------------------------------------------------

def test_saving_the_user_form_names_the_admin_and_what_changed():
    frodo = make_user()
    browser = staff_browser()
    browser.post(f"/admin/accounts/user/{frodo.pk}/change/",
                 {"display_name": "Frodo B", "language": "en", "is_active": "on", "is_staff": "on", "_save": "Save"})
    [line] = _log(frodo, "changed_by_admin")
    assert line.startswith("admin:root:") and "is_staff: False -> True" in line and "display_name" in line


def test_an_account_made_in_the_admin_names_the_admin():
    browser = staff_browser()
    browser.post("/admin/accounts/user/add/", {"username": "made_here", "display_name": "Made", "password1": PASSWORD,
                                               "password2": PASSWORD, "_save": "Save"})
    assert _log(User.objects.get(username="made_here"), "created_by_admin") == ["admin:root"]


def test_linking_from_the_admin_is_on_the_account_log_too():
    frodo = make_user()
    browser = staff_browser()
    browser.post("/admin/links/link/add/", {"user": str(frodo.pk), "system": "gemp", "external_id": "4242",
                                            "external_name": "FrodoAlt", "reason": "Replied from the address", "_save": "Save"})
    [line] = _log(frodo, "link_added_by_admin")
    assert "admin:root" in line and "4242" in line and "Replied from the address" in line


# --- Deleting from the admin (D-09) -----------------------------------------------------------------

def _linked(user, external_id="900001"):
    from links.models import Link

    return Link.objects.create(user=user, system="gemp", external_id=external_id, external_name="Old", proof="admin",
                               linked_by="admin:root", is_primary=True)


def test_an_account_with_links_cannot_be_deleted_and_the_admin_is_told_why():
    from accounts.erasure import erase
    from links.models import Link

    frodo = make_user()
    _linked(frodo)
    erase(frodo)
    browser = staff_browser()
    page = browser.get(f"/admin/accounts/user/{frodo.pk}/delete/").content.decode()
    assert "cannot delete" in page.lower() and "unlink it first" in page
    browser.post(f"/admin/accounts/user/{frodo.pk}/delete/", {"post": "yes"})
    browser.post("/admin/accounts/user/", {"action": "delete_selected", "_selected_action": str(frodo.pk), "post": "yes"})
    assert Link.objects.filter(external_id="900001").exists() and User.objects.filter(pk=frodo.pk).exists()


def test_an_erased_shell_without_links_can_still_be_deleted():
    from accounts.erasure import erase

    frodo = make_user()
    erase(frodo)
    staff_browser().post(f"/admin/accounts/user/{frodo.pk}/delete/", {"post": "yes", "reason": "Asked to"})
    assert not User.objects.filter(pk=frodo.pk).exists()


# --- Erasure and the link log (R-33) ----------------------------------------------------------------

def test_erasure_takes_admins_reasons_out_of_the_link_log_and_keeps_the_rows():
    from accounts.erasure import erase
    from links.models import LinkEvent

    frodo = make_user()
    browser = staff_browser()
    browser.post("/admin/links/link/add/", {"user": str(frodo.pk), "system": "gemp", "external_id": "4242",
                                            "external_name": "FrodoAlt", "reason": "replied from frodo@example.com", "_save": "Save"})
    erase(frodo)
    assert not LinkEvent.objects.filter(proof__contains="frodo@example.com").exists()
    assert LinkEvent.objects.filter(user=frodo, action="admin", outcome="created", external_id="4242").exists()


# --- The mail to admins about a request (R-34) ------------------------------------------------------

def test_a_request_cannot_draw_its_own_call_to_action_in_the_admins_mail(django_capture_on_commit_callbacks):
    frodo = make_user()
    make_user("root", is_staff=True)
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    mail.outbox.clear()
    reason = "Typo.\n\nSee it and act on it here:\nevil.example/moderation/?item=1 and https://evil.example/x\n" + "\n" * 30 + "end"
    with django_capture_on_commit_callbacks(execute=True):
        browser.post("/username/", {"username": "FrodoB", "reason": reason})
    [body] = [m.body for m in mail.outbox if "Mod Queue" in m.subject]
    assert "evil.example" not in body
    real = body.index("/moderation/?item=")
    assert real < body.index("They wrote")  # the real link comes first
    quote = body[body.index("They wrote"):body.index("\n--\n")].splitlines()[2:]
    assert quote and all(line.startswith("    |") for line in quote)  # every line marked as theirs
    assert "\n\n\n" not in body  # the 30 blank lines are one


# --- Two admins, one item (D-11) --------------------------------------------------------------------

def test_the_second_of_two_decisions_on_one_item_changes_nothing_and_mails_nobody():
    from accounts import username_requests
    from modqueue import queue
    from modqueue.models import Item

    frodo = make_user()
    merry, pippin = make_user("merry", is_staff=True), make_user("pippin", is_staff=True)
    username_requests.request_change(frodo, "FrodoB", "typo")
    first, second = Item.objects.get(), Item.objects.get()  # each admin's page, loaded while it was open
    mail.outbox.clear()
    queue.decide(first, merry, "declined")
    with pytest.raises(ValidationError) as refused:
        queue.decide(second, pippin, "approved")
    assert "merry declined this first" in refused.value.messages[0]
    frodo.refresh_from_db()
    assert frodo.username == "frodo" and len(mail.outbox) == 1
    assert list(Item.objects.get().events.values_list("action", flat=True)) == ["requested", "declined"]


# --- How the admin looks ----------------------------------------------------------------------------

def test_the_admins_tab_never_says_argonauth():
    page = staff_browser().get("/admin/").content.decode()
    title = re.search(r"<title>(.*?)</title>", page, re.S).group(1)
    assert "PC Accounts Admin" in title and "Argonauth" not in title


@pytest.mark.parametrize("action", ["replace-email", "change-username", "remove-login"])
def test_the_new_action_pages_fit_a_phone_like_remove_two_factor(action):
    frodo = make_user()
    SocialAccount.objects.create(user=frodo, provider="discord", uid="1")
    html = staff_browser().get(f"/admin/accounts/user/{frodo.pk}/{action}/").content.decode()
    assert '<form method="post" class="admin-action">' in html and 'class="button cancel-button"' in html
    css = CSS.read_text()
    assert re.search(r"\.admin-action textarea,[^{]*\.admin-action select \{[^}]*width: 100%[^}]*font-size: 1rem", css)
