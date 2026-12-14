"""Fourth pass, the admin's area: the admin's stock sign-in form (W-09), half-finished sign-ins
and why a browser was signed out (W-10, U4-06), a remedy on one's own account (N4-K3-05),
the hashing slots for app secrets (W-15), an unreadable second factor (W-18, N4-K5-06), the
defusing in the admins' mail (W-19), and the admin's smaller items (U4-09, U4-10, U4-15,
U4-16 and the Info items)."""
import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client as Browser

from allauth.mfa.totp.internal import auth as totp
from allauth.socialaccount.models import SocialAccount

from accounts import admin_actions, signout
from accounts.models import User
from tests.helpers import PASSWORD, basic, make_client, make_user
from tests.test_hardening import staff_browser

pytestmark = pytest.mark.django_db
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"


def code(secret=SECRET):
    return totp.format_hotp_value(totp.hotp_value(secret, next(totp.yield_hotp_counters_from_time())))


def signed_in_as(browser):
    if browser.get("/accounts/email/").status_code != 200:
        return None
    return browser.session.get("_auth_user_id")


def password_browser(login, second=None):
    browser = Browser()
    response = browser.post("/accounts/login/", {"login": login, "password": PASSWORD})
    where = response.get("Location", "")
    if second is not None and "/2fa/" in where:
        browser.post(where, {"code": second})
    return browser, where


# --- W-09: /admin/login/ ------------------------------------------------------------------------

def test_the_admins_login_form_never_checks_a_password_or_switches_the_account():
    gandalf = make_user("gandalf", is_staff=True, is_superuser=True)
    totp.TOTP.activate(gandalf, SECRET)
    admin = staff_browser()
    root = admin.session["_auth_user_id"]
    response = admin.post("/admin/login/", {"username": "gandalf", "password": PASSWORD})
    assert response.status_code == 302 and response["Location"] == "/admin/"
    assert admin.session["_auth_user_id"] == root
    assert admin.get("/admin/login/")["Location"] == "/admin/"


def test_the_admins_login_form_sends_everyone_else_where_it_did():
    assert Browser().post("/admin/login/", {"username": "root", "password": PASSWORD})["Location"].startswith("/accounts/login/")
    make_user()
    member, _ = password_browser("frodo")
    member.raise_request_exception = False
    assert member.post("/admin/login/", {"username": "frodo", "password": PASSWORD}).status_code == 403


# --- W-10: half-finished sign-ins do not survive signout.everywhere ------------------------------

@pytest.mark.parametrize("why", [signout.EMAIL_REPLACED, signout.LOGIN_REMOVED, signout.SWITCHED_OFF])
def test_a_sign_in_waiting_at_the_second_step_cannot_be_finished_after_everywhere(why):
    frodo = make_user()
    totp.TOTP.activate(frodo, SECRET)
    waiting, where = password_browser("frodo")
    assert "/2fa/authenticate" in where
    signout.everywhere(frodo, why)
    waiting.post(where, {"code": code()})
    assert signed_in_as(waiting) is None


def test_every_kind_of_part_way_sign_in_for_the_account_is_ended_and_no_other():
    from django.contrib.sessions.backends.db import SessionStore
    from django.contrib.sessions.models import Session

    frodo, sam = make_user(), make_user("sam")
    kinds = {
        "account_login": {"user_pk": frodo.pk.hex, "initiated_at": 0},
        "account_authentication_methods_user": str(frodo.pk),
        "pending_connect": {"user": str(frodo.pk), "at": 0},
        "argonauth_verifying": {"user": str(frodo.pk), "email": "frodo@example.com"},
    }
    keys = {}
    for name, value in kinds.items():
        store = SessionStore()
        store[name] = value
        store.create()
        keys[name] = store.session_key
    other = SessionStore()
    other["account_login"] = {"user_pk": sam.pk.hex, "initiated_at": 0}
    other.create()
    signout.everywhere(frodo)
    left = set(Session.objects.values_list("session_key", flat=True))
    assert not left & set(keys.values()), [name for name, key in keys.items() if key in left]
    assert other.session_key in left


# --- U4-06: a browser signed out by everywhere is told the cause ---------------------------------

def _next_page(browser):
    return browser.get("/accounts/login/", follow=True).content.decode()


def test_after_replace_email_the_other_browser_is_told_that_not_a_password_change():
    make_user()
    owner, _ = password_browser("frodo")
    frodo = User.objects.get(username="frodo")
    staff_browser().post(f"/admin/accounts/user/{frodo.pk}/replace-email/",
                         {"email": "frodo-new@example.com", "reason": "Mailbox gone"})
    page = _next_page(owner)
    assert "an admin replaced the email address of your account" in page
    assert "password was changed" not in page


def test_after_remove_login_the_other_browser_is_told_that():
    frodo = make_user()
    login = SocialAccount.objects.create(user=frodo, provider="dummy", uid="frodo-x")
    owner, _ = password_browser("frodo")
    staff_browser().post(f"/admin/accounts/user/{frodo.pk}/remove-login/", {"account": str(login.pk), "reason": "Hijacked"})
    page = _next_page(owner)
    assert "an admin removed a connected login from your account" in page and "password was changed" not in page


def test_a_browser_signed_out_another_way_keeps_the_password_sentence():
    make_user()
    owner, _ = password_browser("frodo")
    other, _ = password_browser("frodo")
    other.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": "a new long password 77",
                                              "password2": "a new long password 77"})
    assert "password was changed" in _next_page(owner)


def test_every_reason_has_its_own_sentence_and_an_unknown_one_a_true_general_one():
    sentences = signout._sentences()
    assert len(set(sentences.values())) == len(sentences)
    make_user()
    owner, _ = password_browser("frodo")
    signout.everywhere(User.objects.get(username="frodo"), "not a reason")
    assert "a change to your account signed it out everywhere" in _next_page(owner)


# --- N4-K3-05: a remedy an admin uses on their own account ---------------------------------------

def test_a_remedy_on_ones_own_account_ends_on_the_sign_in_page_saying_what_happened():
    admin = staff_browser()
    root = User.objects.get(username="root")
    login = SocialAccount.objects.create(user=root, provider="dummy", uid="root-own")
    response = admin.post(f"/admin/accounts/user/{root.pk}/remove-login/", {"account": str(login.pk), "reason": "mine"})
    assert response.status_code == 302 and response["Location"].startswith("/accounts/login/")
    page = admin.get(response["Location"]).content.decode()
    assert "Connected login removed from root" in page and "you were signed out here too" in page
    assert not SocialAccount.objects.filter(pk=login.pk).exists()


# --- W-15: hashing slots for app secrets ---------------------------------------------------------

TOKEN_FORM = {"grant_type": "authorization_code", "code": "x", "redirect_uri": "https://app.example/callback",
              "code_verifier": "x" * 43}


def _token(secret="s3cret", ip="203.0.113.5"):
    return Browser(REMOTE_ADDR=ip).post("/identity/o/api/token", TOKEN_FORM, HTTP_AUTHORIZATION=basic("gemp", secret))


def _lookup(secret="s3cret", ip="203.0.113.5"):
    return Browser(REMOTE_ADDR=ip).get("/api/v1/links/123", HTTP_AUTHORIZATION=basic("gemp", secret))


class _AllSlotsTaken:
    """Every hashing slot held, as by strangers' checks in flight."""

    def __enter__(self):
        from oidc import clients

        self.slots = clients._hashing_slots()
        self.held = 0
        while self.slots.acquire(blocking=False):
            self.held += 1
        return self

    def __exit__(self, *exc):
        for _ in range(self.held):
            self.slots.release()


@pytest.mark.parametrize("at", [_token, _lookup], ids=["token endpoint", "link api"])
def test_a_remembered_right_secret_is_answered_while_every_slot_is_taken(settings, at):
    settings.CLIENT_SECRET_SLOT_WAIT = 0.05
    make_client()
    assert at().status_code in (200, 400)  # checked once, so now remembered
    with _AllSlotsTaken() as taken:
        assert taken.held == settings.CLIENT_SECRET_HASHING_SLOTS
        response = at()
    assert response.status_code in (200, 400) and "Retry-After" not in response


@pytest.mark.parametrize("at", [_token, _lookup], ids=["token endpoint", "link api"])
def test_a_secret_that_needs_a_hash_while_every_slot_is_taken_is_told_to_retry_and_not_counted(settings, at):
    from argonauth.ratelimit import used

    settings.CLIENT_SECRET_SLOT_WAIT = 0.05
    client = make_client()
    with _AllSlotsTaken():
        response = at(secret="a wrong one")
    assert response.status_code == 429 and response["Retry-After"] == "1"
    assert used("client-secret-wrong", f"{client.pk}\0" + _address("203.0.113.5")) == 0
    assert used("client-secret-address", f"{client.pk}\0" + _address("203.0.113.5")) == 0
    assert at().status_code in (200, 400)  # a slot free again: the right secret passes


def _address(ip):
    from argonauth.ratelimit import address_key

    return address_key(ip)


def test_the_token_endpoint_says_why_when_no_slot_was_free(settings):
    settings.CLIENT_SECRET_SLOT_WAIT = 0.05
    make_client()
    with _AllSlotsTaken():
        body = _token().json()
    assert body["error"] == "invalid_request" and "being checked at the moment" in body["error_description"]


def test_only_an_address_that_has_been_right_before_waits_for_a_slot(settings):
    """Decision 15: an address that has presented this client's right secret before waits for
    a slot, up to the half second; any other is answered "busy" at once, so that a flood of
    first checks from new addresses never holds threads waiting."""
    import time

    from django.core.cache import cache

    from oidc import clients

    settings.CLIENT_SECRET_SLOT_WAIT = 0.3
    client = make_client()
    stranger = _address("203.0.113.5")
    with _AllSlotsTaken():
        started = time.monotonic()
        assert clients.check_secret(client, "anything", stranger).busy
        assert time.monotonic() - started < 0.1
    assert clients.check_secret(client, "s3cret", stranger).right
    cache.delete(clients._remembered(client, "s3cret"))  # as after a restore: its secret not remembered
    with _AllSlotsTaken():
        started = time.monotonic()
        assert clients.check_secret(client, "s3cret", stranger).busy
        assert time.monotonic() - started >= 0.25  # it waited, as a known address does


def test_no_more_than_the_slots_hash_at_once(settings):
    """Eight checks started together: never more than the slots in the hash at the same moment."""
    import threading
    import time

    from allauth.idp.oidc.models import Client

    from oidc import clients

    settings.CLIENT_SECRET_HASHING_SLOTS = 2
    settings.CLIENT_SECRET_SLOT_WAIT = 5
    client = make_client()
    lock, inside, most = threading.Lock(), [0], [0]

    def slow_hash(self, secret):
        with lock:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.05)
        with lock:
            inside[0] -= 1
        return False

    from unittest import mock

    with mock.patch.object(Client, "check_secret", slow_hash):
        threads = [threading.Thread(target=clients._hash_in_a_slot, args=(client, "x", 5)) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert most[0] == 2


def test_the_slots_are_a_setting_passed_by_compose_and_documented():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    assert "ARGONAUTH_SECRET_HASHING_SLOTS: ${ARGONAUTH_SECRET_HASHING_SLOTS:-}" in (root / "docker/docker-compose.yml").read_text()
    for example in ("docker/.env.prod.example", "docker/.env.local.example"):
        assert "#ARGONAUTH_SECRET_HASHING_SLOTS=2" in (root / example).read_text()


# --- W-18, N4-K5-06: an unreadable second factor, signed in ---------------------------------------

K2 = "k" * 64


def _signed_in_with_two_factor(settings):
    from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes

    frodo = make_user()
    totp.TOTP.activate(frodo, SECRET)
    RecoveryCodes.activate(frodo)
    browser, _ = password_browser("frodo", second=code())
    settings.SECOND_FACTOR_KEY = K2
    return frodo, browser


def test_the_two_factor_pages_say_what_is_wrong_and_what_to_do(settings):
    _, browser = _signed_in_with_two_factor(settings)
    browser.raise_request_exception = False
    pages = {"/accounts/2fa/": browser.get("/accounts/2fa/")}
    browser.post("/accounts/reauthenticate/", {"password": PASSWORD})
    for url in ("/accounts/2fa/recovery-codes/", "/accounts/2fa/recovery-codes/download/"):
        pages[url] = browser.get(url)
    for url, response in pages.items():
        body = response.content.decode()
        assert response.status_code == 200, url
        assert "be read here" in body and settings.CONTACT_EMAIL in body, url


def test_the_admins_are_mailed_once_a_day_per_account_and_with_no_secret(settings):
    settings.ADMINS = [("Admin", "admin@example.com")]
    frodo, browser = _signed_in_with_two_factor(settings)
    secret_row = frodo.authenticator_set.first().data["secret"]
    mail.outbox.clear()
    for _ in range(3):
        browser.get("/accounts/2fa/")
    to_admins = [m for m in mail.outbox if m.to == ["admin@example.com"]]
    assert len(to_admins) == 1
    text = to_admins[0].subject + to_admins[0].body
    assert str(frodo.pk) in text and SECRET not in text and secret_row not in text


# --- W-19: the defusing in the admins' mail -------------------------------------------------------

@pytest.mark.parametrize("hidden", [
    "evil­.example", "evil​.example", "evil.​example", "eviĺ.example", "ⓔⓥⓘⓛ.example",
    "evil．example", "evil․example", "evil﹒example", "evil。example", "ｅｖｉｌ.example",
    "evil⁠.example", "evil‍.example",
])
def test_no_hidden_dot_survives_the_defusing(hidden):
    import re
    import unicodedata

    from modqueue.queue import harmless

    out = harmless(f"see {hidden} now")
    read = "".join(c for c in unicodedata.normalize("NFKC", out) if unicodedata.category(c) not in ("Cf", "Mn"))
    assert not re.search(r"\w[.。]\w", read), out


def test_honest_text_stays_readable():
    from modqueue.queue import harmless

    text = "I'm Frodo. Please rename me to Frodó, as on Discord. Thanks!"
    assert harmless(text) == text


# --- N4-K3-06: Replace Email Address's line keeps the new address ---------------------------------

def test_replace_emails_line_keeps_the_new_address_and_counts_what_it_cannot_list():
    from allauth.account.models import EmailAddress

    from accounts.events import DETAIL_MAX
    from accounts.models import AccountEvent

    frodo = make_user()
    long_local = "x" * 60
    for n in range(40):
        EmailAddress.objects.create(user=frodo, email=f"{n:02d}{long_local}@{'d' * 150}.example", verified=False)
    staff_browser().post(f"/admin/accounts/user/{frodo.pk}/replace-email/", {"email": "new@example.com", "reason": "Gone"})
    [line] = AccountEvent.objects.filter(user=frodo, kind="email_replaced_by_admin").values_list("detail", flat=True)
    assert len(line) <= DETAIL_MAX
    assert line.startswith("admin:root. Reason: Gone. ") and line.endswith("-> new@example.com. Signed out everywhere.")
    assert " more -> new@example.com" in line


# --- U4-16: a rename that closes the person's open request tells them -------------------------------

def test_an_admin_rename_tells_the_person_their_open_request_was_closed():
    from accounts import username_requests

    frodo = make_user()
    username_requests.request_change(frodo, "Peregrin", "My real name")
    admin = staff_browser()
    mail.outbox.clear()
    admin.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "pip_x", "reason": "Asked on Discord"})
    [sent] = [m for m in mail.outbox if m.to == ["frodo@example.com"]]
    assert "Your request to become Peregrin was closed" in sent.body


def test_a_rename_with_no_open_request_says_nothing_of_one():
    frodo = make_user()
    admin = staff_browser()
    mail.outbox.clear()
    admin.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "pip_x", "reason": "Asked"})
    [sent] = [m for m in mail.outbox if m.to == ["frodo@example.com"]]
    assert "request to become" not in sent.body


# --- Release This Name tells the person ----------------------------------------------------------

def test_release_this_name_emails_the_person_it_was_held_for():
    from accounts.models import ReservedName

    frodo = make_user()
    admin = staff_browser()
    admin.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "frodo_new", "reason": "Asked"})
    hold = ReservedName.objects.get(name="frodo", source=ReservedName.HELD)
    mail.outbox.clear()
    admin.post(f"/admin/accounts/reservedname/{hold.pk}/release/", {"reason": "They asked to free it"})
    [sent] = [m for m in mail.outbox if m.to == ["frodo@example.com"]]
    assert "Old Username" in sent.subject and "frodo" in sent.body and "frodo_new" in sent.body


# --- U4-15: the admin's password page ----------------------------------------------------------------

def test_the_password_page_does_not_offer_switching_off_where_it_is_refused_and_says_why_once():
    frodo = make_user()
    admin = staff_browser()
    url = f"/admin/accounts/user/{frodo.pk}/password/"
    page = admin.get(url).content.decode()
    assert 'name="usable_password"' not in page and 'name="unset-password"' not in page
    assert page.count("has no connected login") == 1
    refused = admin.post(url, {"usable_password": "false", "unset-password": "1"}).content.decode()
    assert refused.count("has no connected login") == 1 and "Please correct the error" not in refused
    frodo.refresh_from_db()
    assert frodo.has_usable_password()


def test_the_password_page_still_offers_switching_off_where_there_is_a_connected_login():
    frodo = make_user()
    SocialAccount.objects.create(user=frodo, provider="dummy", uid="frodo-d")
    page = staff_browser().get(f"/admin/accounts/user/{frodo.pk}/password/").content.decode()
    assert 'name="usable_password"' in page and 'name="unset-password"' in page


# --- U4-09: the Account Log ----------------------------------------------------------------------

def test_the_account_log_names_the_admin_in_the_sentence_and_shows_the_reason_first():
    from accounts.event_words import sentence

    frodo = make_user()
    admin = staff_browser()
    admin.post(f"/admin/accounts/user/{frodo.pk}/replace-email/", {"email": "new@example.com", "reason": "Mailbox gone"})
    page = admin.get(f"/admin/accounts/accountevent/?user__id__exact={frodo.pk}").content.decode()
    assert "root replaced the email address." in page
    assert "Reason: Mailbox gone." in page and "admin:root" not in page
    assert sentence("two_factor_removed_by_admin", "command line: lost phone") == "An admin removed two-factor authentication."


def test_one_accounts_log_leaves_out_the_account_column_and_dates_say_their_zone():
    from accounts.models import AccountEvent

    frodo = make_user()
    AccountEvent.objects.create(user=frodo, kind="signed_in")
    admin = staff_browser()
    one = admin.get(f"/admin/accounts/accountevent/?user__id__exact={frodo.pk}").content.decode()
    every = admin.get("/admin/accounts/accountevent/").content.decode()
    assert "column-user" not in one and "column-user" in every
    assert " UTC</" in one


def test_the_account_logs_filter_lists_sentences():
    frodo = make_user()
    from accounts.models import AccountEvent

    AccountEvent.objects.create(user=frodo, kind="login_removed_by_admin", detail="admin:root. Reason: r. X.")
    page = staff_browser().get("/admin/accounts/accountevent/").content.decode()
    filters = page.split('id="changelist-filter"', 1)[1]
    assert ">An admin removed a connected login.</a>" in filters and ">login_removed_by_admin<" not in filters


# --- U4-10: Delete ---------------------------------------------------------------------------------

def test_delete_is_the_sites_own_page_asking_a_reason_and_saying_what_happens():
    frodo = make_user()
    page = staff_browser().get(f"/admin/accounts/user/{frodo.pk}/delete/").content.decode()
    assert "<h1>Delete: frodo</h1>" in page and 'name="reason"' in page
    assert "The person is not emailed." in page and "erase_account" in page
    assert "Are you sure" not in page and "Yes, I’m sure" not in page


def test_delete_without_a_reason_deletes_nothing():
    frodo = make_user()
    admin = staff_browser()
    page = admin.post(f"/admin/accounts/user/{frodo.pk}/delete/", {"post": "yes"}).content.decode()
    assert "Give a reason." in page and User.objects.filter(pk=frodo.pk).exists()
    a, b = make_user("aaa"), make_user("bbb")
    page = admin.post("/admin/accounts/user/", {"action": "delete_selected", "_selected_action": [str(a.pk), str(b.pk)],
                                                "post": "yes"}).content.decode()
    assert "Give a reason." in page and User.objects.filter(pk__in=[a.pk, b.pk]).count() == 2


@pytest.mark.parametrize("bulk", [False, True])
def test_a_deletion_keeps_who_why_and_the_id_and_takes_the_names_out_of_the_history(bulk):
    from django.contrib.admin.models import DELETION, LogEntry

    from links.models import LinkEvent

    frodo = make_user()
    admin = staff_browser()
    admin.post(f"/admin/accounts/user/{frodo.pk}/change-username/", {"username": "frodo_b", "reason": "from frodo@example.com"})
    LinkEvent.objects.create(action="admin", outcome="unlinked", actor="admin:root", user=frodo, proof="frodo@example.com said so")
    assert LogEntry.objects.filter(object_id=str(frodo.pk)).exists()
    if bulk:
        admin.post("/admin/accounts/user/", {"action": "delete_selected", "_selected_action": [str(frodo.pk)], "post": "yes",
                                             "reason": "Spam account"})
    else:
        admin.post(f"/admin/accounts/user/{frodo.pk}/delete/", {"post": "yes", "reason": "Spam account"})
    assert not User.objects.filter(pk=frodo.pk).exists()
    [entry] = LogEntry.objects.filter(object_id=str(frodo.pk))
    assert entry.action_flag == DELETION and entry.user.username == "root"
    assert entry.object_repr == str(frodo.pk) and "Spam account" in entry.change_message
    assert not LinkEvent.objects.filter(proof__contains="frodo@example.com").exists()


def test_a_staff_account_is_never_deleted_ones_own_included(settings, tmp_path):
    """Decision 18: Delete refuses a staff account until its staff status is removed, which
    covers one's own account and the last superuser, and keeps the admin history it wrote."""
    settings.ERASURE_LIST_FILE = tmp_path / "erasures.log"
    admin = staff_browser()
    root = User.objects.get(username="root")
    gandalf = make_user("gandalf", is_staff=True)
    for target in (root, gandalf):
        page = admin.post(f"/admin/accounts/user/{target.pk}/delete/", {"post": "yes", "reason": "Leaving"})
        assert page.status_code == 200 and "is a staff account" in page.content.decode()
        admin.post("/admin/accounts/user/", {"action": "delete_selected", "_selected_action": [str(target.pk)], "post": "yes",
                                             "reason": "Leaving"})
        assert User.objects.filter(pk=target.pk).exists()
    with pytest.raises(ValidationError):
        admin_actions.delete_account(gandalf)
    assert not settings.ERASURE_LIST_FILE.exists()


def test_who_deleted_an_account_and_why_is_kept_beside_the_erasure_list(settings, tmp_path, django_capture_on_commit_callbacks):
    """Decision 18: the admin's own history goes with that admin's account, should it ever be
    deleted after being made ordinary again; the erasure list keeps who and why regardless."""
    settings.ERASURE_LIST_FILE = tmp_path / "erasures.log"
    admin = staff_browser()
    root = User.objects.get(username="root")
    spam = make_user("spammer")
    with django_capture_on_commit_callbacks(execute=True):
        admin.post(f"/admin/accounts/user/{spam.pk}/delete/", {"post": "yes", "reason": "Spam\naccount"})
    [line] = settings.ERASURE_LIST_FILE.read_text().splitlines()
    when, deleted, rest = line.split(" ", 2)
    assert deleted == str(spam.pk) and rest == f"deleted by {root.pk} (root): Spam account"


# --- N4-K3-07: erase_account --id ------------------------------------------------------------------

def test_erase_account_by_id_never_matches_a_username_that_looks_like_one():
    from django.core.management import CommandError, call_command

    live = make_user("deadbeef")
    with pytest.raises(CommandError):
        call_command("erase_account", "deadbeef", "--id", "--yes")
    live.refresh_from_db()
    assert live.erased_at is None
    call_command("erase_account", str(live.pk), "--id", "--yes")
    live.refresh_from_db()
    assert live.erased_at is not None


# --- An old signing key that is only a public key --------------------------------------------------

def test_an_old_signing_key_file_holding_only_a_public_key_is_refused_at_start(tmp_path):
    from cryptography.hazmat.primitives import serialization

    from oidc.keys import new_signing_key_pem
    from tests.test_settings import PROD, load

    (tmp_path / "oidc_signing_key.pem").write_text(new_signing_key_pem())
    public = serialization.load_pem_private_key(new_signing_key_pem().encode(), None).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    (tmp_path / "oidc_signing_key.old.pem").write_text(public)
    out = load({**PROD, "ARGONAUTH_SIGNING_KEY_FILE": str(tmp_path / "oidc_signing_key.pem")})
    assert out.returncode != 0 and "is not a private key" in out.stderr


# --- A-13: the private allauth symbols app/accounts relies on ---------------------------------------

def _parameters(function):
    import inspect

    return list(inspect.signature(function).parameters)


def test_the_allauth_internals_the_accounts_app_uses_still_exist_with_the_same_parameters():
    """The sign-in path (Q-07's confirm-elsewhere, the stale pending sign-in), the adapter, the
    second-factor forms and signout.everywhere's list of half-finished sign-ins use these."""
    import inspect

    from allauth.account.internal import stagekit, userkit
    from allauth.account.internal.flows import email_verification, login
    from allauth.account.models import Login
    from allauth.account.stages import EmailVerificationStage, LoginStage, LoginStageController
    from allauth.mfa.base.forms import AuthenticateForm, ReauthenticateForm
    from allauth.mfa.totp.forms import ActivateTOTPForm
    from allauth.mfa.totp.internal import auth as totp_auth

    assert _parameters(email_verification.verify_email_and_resume) == ["request", "verification"]
    assert _parameters(email_verification.handle_verification_email_rate_limit)[:2] == ["request", "email"]
    assert _parameters(email_verification.send_verification_email_to_address)[:2] == ["request", "address"]
    assert _parameters(login.perform_password_login) == ["request", "credentials", "login"]
    assert _parameters(login.perform_login) == ["request", "login"]
    assert _parameters(login.record_authentication)[:3] == ["request", "user", "method"]
    assert _parameters(stagekit.unstash_login) == ["request", "peek"]
    assert _parameters(stagekit.clear_login) == ["request"]
    assert _parameters(userkit.get_user_by_username) == ["username"]
    assert _parameters(LoginStageController.enter) == ["request", "stage_key"]
    assert _parameters(LoginStage.exit) == ["self"] and EmailVerificationStage.key == "verify_email"
    assert callable(totp_auth.generate_totp_secret) and totp_auth.SECRET_SESSION_KEY == "mfa.totp.secret"
    assert "clean_code" in AuthenticateForm.__dict__ or hasattr(AuthenticateForm, "clean_code")
    assert hasattr(ReauthenticateForm, "clean_code")
    assert "self.secret" in inspect.getsource(ActivateTOTPForm.__init__)
    # The session keys signout.PENDING_SIGN_INS reads, and where they hold the account
    assert stagekit.LOGIN_SESSION_KEY == "account_login"
    assert login._AUTHENTICATION_METHODS_USER_SESSION_KEY == "account_authentication_methods_user"
    assert "user_pk" in inspect.getsource(Login.serialize)
    assert {key for key, _ in signout.PENDING_SIGN_INS} >= {stagekit.LOGIN_SESSION_KEY, login._AUTHENTICATION_METHODS_USER_SESSION_KEY}
