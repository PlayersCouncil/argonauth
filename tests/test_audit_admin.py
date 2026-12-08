"""The 2026-11-23 audit: the admin and what is stored about second factors (R-06, R-18,
R-33, R-40)."""
import json

import pytest
from django.core import mail
from django.core.management import CommandError, call_command

from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal.auth import TOTP
from allauth.socialaccount.models import SocialAccount

from accounts.models import AccountEvent

from .helpers import make_user
from .test_hardening import staff_browser

pytestmark = pytest.mark.django_db
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


# --- R-18 ---------------------------------------------------------------------------------

def test_authenticators_are_not_in_the_admin_at_all():
    frodo = make_user()
    TOTP.activate(frodo, SECRET)
    browser = staff_browser()
    row = Authenticator.objects.get(user=frodo, type="totp")
    assert browser.get(f"/admin/mfa/authenticator/{row.pk}/change/").status_code == 404
    browser.post("/admin/mfa/authenticator/add/", {"user": str(frodo.pk), "type": "totp", "data": json.dumps({"secret": SECRET})})
    assert not Authenticator.objects.filter(user=frodo).exclude(pk=row.pk).exists()
    for gone in ("/admin/socialaccount/socialapp/", "/admin/socialaccount/socialtoken/"):
        assert browser.get(gone).status_code == 404


def test_addresses_connected_logins_and_sessions_can_be_looked_at_and_nothing_more():
    frodo = make_user()
    address = EmailAddress.objects.create(user=frodo, email="other@example.com", verified=False, primary=False)
    login = SocialAccount.objects.create(user=frodo, provider="dummy", uid="1", extra_data={"private": "detail"})
    browser = staff_browser()
    for path in ("/admin/account/emailaddress/", "/admin/socialaccount/socialaccount/", "/admin/usersessions/usersession/"):
        assert browser.get(path).status_code == 200
        assert browser.get(path + "add/").status_code == 403
    assert browser.post(f"/admin/account/emailaddress/{address.pk}/change/", {"user": str(frodo.pk), "email": address.email, "verified": "on"}).status_code == 403
    assert browser.post(f"/admin/socialaccount/socialaccount/{login.pk}/delete/", {"post": "yes"}).status_code == 403
    address.refresh_from_db()
    assert not address.verified and SocialAccount.objects.filter(pk=login.pk).exists()
    page = browser.get(f"/admin/socialaccount/socialaccount/{login.pk}/change/").content.decode()
    assert "detail" not in page.split('<div id="content"', 1)[1]  # the page itself: the header has a <details>, the language picker


def test_an_admin_setting_someones_password_is_in_the_account_log_and_the_person_is_told():
    frodo = make_user()
    browser = staff_browser()
    mail.outbox.clear()
    new = "brand new password 42"
    response = browser.post(f"/admin/accounts/user/{frodo.pk}/password/", {"password1": new, "password2": new, "usable_password": "true"})
    assert response.status_code == 302
    frodo.refresh_from_db()
    assert frodo.check_password(new)
    event = AccountEvent.objects.get(user=frodo, kind="password_set_by_admin")
    assert event.detail == "admin:root"
    assert [m.to for m in mail.outbox] == [["frodo@example.com"]] and "Changed By An Admin" in mail.outbox[0].subject
    # Opening the form, or a form that fails, tells nobody anything
    mail.outbox.clear()
    browser.get(f"/admin/accounts/user/{frodo.pk}/password/")
    browser.post(f"/admin/accounts/user/{frodo.pk}/password/", {"password1": "a", "password2": "b", "usable_password": "true"})
    assert not mail.outbox and AccountEvent.objects.filter(kind="password_set_by_admin").count() == 1


def test_the_accounts_email_field_cannot_be_edited_in_the_admin():
    frodo = make_user()
    page = staff_browser().get(f"/admin/accounts/user/{frodo.pk}/change/").content.decode()
    assert 'name="email"' not in page and "frodo@example.com" in page


# --- R-06: second factors as stored -----------------------------------------------------------

def test_authenticator_secrets_and_recovery_seeds_are_encrypted_in_the_database(settings):
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes

    frodo = make_user()
    TOTP.activate(frodo, SECRET)
    RecoveryCodes.activate(frodo)
    stored = {row.type: json.dumps(row.data) for row in Authenticator.objects.filter(user=frodo)}
    assert SECRET not in stored["totp"] and "enc2:" in stored["totp"] and "enc2:" in stored["recovery_codes"]
    totp = Authenticator.objects.get(user=frodo, type="totp").wrap()
    assert totp.instance.data["secret"] != SECRET

    from allauth.mfa.adapter import get_adapter

    adapter = get_adapter()
    assert adapter.decrypt(Authenticator.objects.get(user=frodo, type="totp").data["secret"]) == SECRET
    # A row in the clear is refused, unless a dev machine allows it (third pass)
    with pytest.raises(ValueError, match="in the clear"):
        adapter.decrypt("PLAINFROMBEFORE")
    settings.SECOND_FACTOR_PLAINTEXT_ACCEPTED = True
    assert adapter.decrypt("PLAINFROMBEFORE") == "PLAINFROMBEFORE"
    settings.SECOND_FACTOR_PLAINTEXT_ACCEPTED = False
    # After the second-factor key is changed, the old one (ARGONAUTH_MFA_KEY_OLD) still reads it...
    sealed = adapter.encrypt(SECRET)
    settings.SECOND_FACTOR_KEY_FALLBACKS = [settings.SECOND_FACTOR_KEY]
    settings.SECOND_FACTOR_KEY = "a different key altogether"
    assert adapter.decrypt(sealed) == SECRET
    # ...and without it, the failure says what to look at
    settings.SECOND_FACTOR_KEY_FALLBACKS = []
    with pytest.raises(ValueError, match="ARGONAUTH_MFA_KEY"):
        adapter.decrypt(sealed)


# --- R-33, R-40 ---------------------------------------------------------------------------------

def test_erasing_an_account_clears_it_from_the_admins_own_history():
    from django.contrib.admin.models import LogEntry

    from accounts.erasure import erase

    frodo, sam = make_user(), make_user("sam", "Sam")
    for user in (frodo, sam):
        TOTP.activate(user, SECRET)
    browser = staff_browser()
    for user in (frodo, sam):
        browser.post(f"/admin/accounts/user/{user.pk}/remove-two-factor/", {"reason": f"Replied from {user.email}"})
    erase(frodo)
    assert [entry.object_id for entry in LogEntry.objects.all()] == [str(sam.pk)]


@pytest.mark.parametrize("who", ["frodó", "ｆｒｏｄｏ", "frodo@exämple.com", "nobody"])
def test_admin_commands_do_not_take_a_look_alike_for_the_account(who):
    """Only shows on MariaDB, where the database calls these equal."""
    frodo = make_user()
    TOTP.activate(frodo, SECRET)
    for command, extra in (("remove_two_factor", ["--reason", "x", "--yes"]), ("erase_account", ["--yes"])):
        with pytest.raises(CommandError, match="0 accounts match"):
            call_command(command, who, *extra)
    frodo.refresh_from_db()
    assert frodo.erased_at is None and Authenticator.objects.filter(user=frodo).exists()


@pytest.mark.parametrize("who", ["FRODO", "Frodo@Example.com"])
def test_admin_commands_still_ignore_upper_and_lower_case(who):
    frodo = make_user()
    TOTP.activate(frodo, SECRET)
    call_command("remove_two_factor", who, "--reason", "x", "--yes")
    assert not Authenticator.objects.filter(user=frodo).exists()


def test_remove_two_factor_asks_before_acting(monkeypatch):
    frodo = make_user()
    TOTP.activate(frodo, SECRET)
    monkeypatch.setattr("builtins.input", lambda prompt: "not-frodo")
    with pytest.raises(CommandError, match="Not confirmed"):
        call_command("remove_two_factor", "frodo", "--reason", "x")
    assert Authenticator.objects.filter(user=frodo).exists()
    monkeypatch.setattr("builtins.input", lambda prompt: "frodo")
    call_command("remove_two_factor", "frodo", "--reason", "x")
    assert not Authenticator.objects.filter(user=frodo).exists()
