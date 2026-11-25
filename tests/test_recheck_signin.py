"""Wrong passwords: a wait that grows, by name and place (accounts/throttle.py), and the
sign-ups that may wait on one unverified address (accounts/emails.py)."""
import re
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

import pytest
from django.contrib.auth.hashers import check_password as real_check
from django.core import mail
from django.test import Client as Browser
from django.utils import timezone

from accounts.models import AccountEvent, User
from tests.helpers import PASSWORD, make_user, sign_up

pytestmark = pytest.mark.django_db
WRONG = "not the password at all"
HOME, ELSEWHERE = "198.51.100.1", "203.0.113.9"


def guess(login, ip=HOME, password=WRONG):
    """"in", "wrong", or the number of seconds the page says to wait."""
    response = Browser(REMOTE_ADDR=ip).post("/accounts/login/", {"login": login, "password": password})
    if response.status_code == 302:
        return "in"
    told = re.search(r"Too many wrong passwords[^.]*\. Try again in (\d+) seconds?", response.content.decode())
    return int(told.group(1)) if told else "wrong"


@contextmanager
def later(seconds):
    now = timezone.now() + timedelta(seconds=seconds)
    with mock.patch.object(timezone, "now", return_value=now):
        yield


@contextmanager
def counting_hashes():
    calls = []
    with mock.patch("django.contrib.auth.base_user.check_password", side_effect=lambda *a, **k: calls.append(1) or real_check(*a, **k)):
        yield calls


def test_three_free_tries_then_a_wait_that_doubles_up_to_a_minute():
    make_user()
    assert [guess("frodo") for _ in range(3)] == ["wrong", "wrong", "wrong"]
    assert guess("frodo") == 1  # refused: told to wait, in real seconds
    waits, clock = [], 0
    for _ in range(9):
        clock += 61
        with later(clock):
            assert guess("frodo") == "wrong"  # the wait is over, so this one is checked...
            waits.append(guess("frodo"))  # ...and the next must wait longer
    assert waits == [2, 4, 8, 16, 32, 60, 60, 60, 60]


def test_while_waiting_nothing_is_hashed_and_nothing_is_counted():
    make_user()
    for _ in range(3):
        guess("frodo")
    with counting_hashes() as hashed:
        assert [guess("frodo") for _ in range(20)] == [1] * 20  # the wait did not grow
    assert not hashed
    assert AccountEvent.objects.filter(kind="wrong_password").count() == 3


def test_the_right_password_after_the_wait_gets_in_and_starts_the_count_again():
    make_user()
    for _ in range(3):
        guess("frodo")
    assert guess("frodo", password=PASSWORD) == 1  # even the right one waits its second
    with later(2):
        assert guess("frodo", password=PASSWORD) == "in"
        assert [guess("frodo") for _ in range(3)] == ["wrong"] * 3  # three free tries again


def test_someone_guessing_from_one_place_does_not_slow_the_owner_elsewhere():
    make_user()
    for _ in range(4):
        guess("frodo", ip=ELSEWHERE)
    assert isinstance(guess("frodo", ip=ELSEWHERE), int)
    assert guess("frodo", password=PASSWORD) == "in"
    assert guess("FRODO ", ip=ELSEWHERE) == guess("frodo", ip=ELSEWHERE)  # case and spaces are the same name
    # A whole IPv6 /64 is one place
    for _ in range(3):
        guess("frodo", ip="2001:db8:1:2::1")
    assert isinstance(guess("frodo", ip="2001:db8:1:2:ffff::9"), int)


@pytest.mark.parametrize("first, then", [
    ("frodo", ["frodo@example.com", "sam@example.com", "nobody@example.com"]),  # which address is frodo's?
    ("frodo@example.com", ["ｆrodo@example.com"]),  # is this address registered? (its look-alike)
    ("ghost@example.com", ["ｇhost@example.com"]),
])
def test_a_wait_on_one_name_shows_nothing_about_any_other(first, then):
    """Re-check S-02: with a lockout on the account, locking a username and then trying
    addresses showed which one was that account's, and a look-alike of a locked address
    answered differently for a registered address than for an unregistered one."""
    make_user()
    make_user("sam")
    for _ in range(4):
        guess(first)
    assert isinstance(guess(first), int)
    assert [guess(name) for name in then] == ["wrong"] * len(then)


def test_a_name_nobody_has_waits_exactly_as_a_real_one_does():
    make_user()
    real = [guess("frodo") for _ in range(6)]
    nobody = [guess("nobody_at_all") for _ in range(6)]
    assert real == nobody == ["wrong", "wrong", "wrong", 1, 1, 1]


def test_many_addresses_guessing_at_one_name_reach_the_backstop_registered_or_not(settings):
    settings.PASSWORD_WRONG_ANYWHERE = (10, 3600)
    make_user()
    for name in ("frodo", "nobody_at_all"):
        answers = [guess(name, ip=f"198.18.0.{n + 1}") for n in range(12)]
        assert answers[:11] == ["wrong"] * 11 and answers[11] == 60, name
        assert guess(name, ip="198.18.9.9", password=PASSWORD) == 60  # from anywhere
    with later(61):
        assert guess("frodo", ip="198.18.9.9", password=PASSWORD) == "in"


def test_a_completed_password_reset_clears_the_wait(client):
    make_user()
    for _ in range(4):
        guess("frodo")
        guess("frodo@example.com")
    assert isinstance(guess("frodo"), int) and isinstance(guess("frodo@example.com"), int)
    client.defaults["REMOTE_ADDR"] = HOME
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+/accounts/password/reset/key/\S+", mail.outbox[-1].body).group(0)
    page = client.get(link, follow=True)
    new = "a brand new pass phrase"
    assert client.post(page.redirect_chain[-1][0], {"password1": new, "password2": new}).status_code == 302
    assert guess("frodo", password=new) == "in"
    assert guess("frodo@example.com", password=new) == "in"


def test_too_many_wrong_passwords_from_one_network_says_it_was_the_network(settings):
    settings.LOGIN_FAILURES_PER_ADDRESS = (6, 60)
    for n in range(8):
        make_user(f"victim{n}")
    assert [guess(f"victim{n}") for n in range(6)] == ["wrong"] * 6
    page = Browser(REMOTE_ADDR=HOME).post("/accounts/login/", {"login": "victim7", "password": PASSWORD}).content.decode()
    assert re.search(r"Too many wrong passwords have come from your network\. Try again in \d+ seconds?\.", page)
    assert guess("victim7", ip=ELSEWHERE, password=PASSWORD) == "in"


def test_the_old_password_box_and_confirm_its_you_wait_the_same_way(client):
    make_user()
    client.defaults["REMOTE_ADDR"] = HOME
    client.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    new = "a brand new pass phrase"

    def change(old):
        return client.post("/accounts/password/change/", {"oldpassword": old, "password1": new, "password2": new})

    for _ in range(3):
        assert "Too many wrong passwords" not in change(WRONG).content.decode()
    with counting_hashes() as hashed:
        assert "Try again in 1 second" in change(PASSWORD).content.decode()
        page = client.post("/accounts/reauthenticate/?next=/accounts/email/", {"password": PASSWORD}).content.decode()
        assert "Try again in 1 second" in page  # one count for both: the same name from the same place
    assert not hashed
    assert client.get("/").status_code == 200  # still signed in: no session is ended by any of this
    with later(2):
        assert change(PASSWORD).status_code == 302


def test_the_account_log_does_not_fill_with_wrong_passwords_from_many_places():
    frodo = make_user()
    for n in range(30):
        guess("frodo", ip=f"198.51.111.{n}")
    assert AccountEvent.objects.filter(user=frodo, kind="wrong_password").count() == 5


# --- Sign-ups waiting on one unverified address ----------------------------------------------

def test_at_most_two_sign_ups_wait_on_one_address_and_a_third_drops_the_oldest():
    for n in range(5):
        assert sign_up(Browser(REMOTE_ADDR=f"198.18.10.{n + 1}"), username=f"waiting{n}", email="pile@example.com").status_code == 302
    assert sorted(User.objects.filter(emailaddress__email="pile@example.com").values_list("username", flat=True)) == ["waiting3", "waiting4"]


def test_a_sign_in_by_an_unverified_address_checks_one_account_the_newest():
    for n in range(2):
        sign_up(Browser(), username=f"waiting{n}", email="pile@example.com", password1=f"the pass phrase number {n}", password2=f"the pass phrase number {n}")
    assert User.objects.filter(emailaddress__email="pile@example.com").count() == 2
    with counting_hashes() as hashed:
        guess("pile@example.com")
    assert len(hashed) == 1
    # The older one's password is not tried at all; the newer one's reaches "confirm your email"
    assert guess("pile@example.com", ip=ELSEWHERE, password="the pass phrase number 0") == "wrong"
    response = Browser().post("/accounts/login/", {"login": "pile@example.com", "password": "the pass phrase number 1"})
    assert response.status_code == 302 and response["Location"] == "/accounts/confirm-email/"


def test_dropping_never_touches_an_account_that_is_more_than_an_unfinished_sign_up():
    from allauth.account.models import EmailAddress

    from accounts import emails

    kept = []
    for n, extra in enumerate(({"is_staff": True}, {"last_login": timezone.now()})):
        user = User.objects.create_user(username=f"kept{n}", password=PASSWORD, **extra)
        EmailAddress.objects.create(user=user, email="pile@example.com", verified=False, primary=True)
        kept.append(user.pk)
    for n in range(3):
        sign_up(Browser(), username=f"waiting{n}", email="pile@example.com")
    assert emails.drop_older_waiting_sign_ups("pile@example.com") == 0
    assert set(kept) <= set(User.objects.values_list("pk", flat=True))
    assert not User.objects.filter(username="waiting0").exists()


# --- Only the person who registered can confirm an address (re-check S-03) --------------------

def test_a_link_opened_in_another_browser_confirms_nothing_until_the_accounts_password_is_given():
    from allauth.account.models import EmailAddress

    from tests.helpers import verification_link

    sign_up(Browser())  # Mallory registers "Frodo" with the victim's address
    link = verification_link()
    victim = Browser(REMOTE_ADDR=ELSEWHERE)
    page = victim.get(link).content.decode()
    assert "enter the password of <strong>Frodo</strong>" in page and 'name="password"' in page
    assert "If you did not create that account, close this page" in page
    for sent in ({}, {"password": ""}, {"password": WRONG}):
        # Each refusal is shown by the page the POST redirects to (Q-07: Back never resends it)
        answer = victim.post(link, sent, follow=True)
        assert answer.status_code == 200 and not EmailAddress.objects.get(email="frodo@example.com").verified
    assert "That isn&#x27;t the password for this account." in answer.content.decode()
    assert victim.post(link, {"password": PASSWORD}).status_code == 302
    assert EmailAddress.objects.get(email="frodo@example.com").verified
    # The right password was just proved here: that browser is signed in by it (Q-07)
    assert victim.session["_auth_user_id"] == str(User.objects.get(username="Frodo").pk)


def test_wrong_passwords_on_the_confirmation_page_wait_like_any_others():
    from tests.helpers import verification_link

    sign_up(Browser())
    link = verification_link()
    victim = Browser(REMOTE_ADDR=ELSEWHERE)
    for _ in range(3):
        victim.post(link, {"password": WRONG})
    assert "Try again in 1 second" in victim.post(link, {"password": PASSWORD}, follow=True).content.decode()


def test_the_browser_that_registered_and_one_signed_in_to_the_account_just_press_confirm(client):
    from allauth.account.models import EmailAddress

    from tests.helpers import verification_link

    sign_up(client)
    link = verification_link()
    assert 'name="password"' not in client.get(link).content.decode()
    assert client.post(link).status_code == 302 and EmailAddress.objects.get(email="frodo@example.com").verified
    # An address added later: signed in to the account, the button is enough
    frodo = User.objects.get(username="Frodo")
    added = EmailAddress.objects.create(user=frodo, email="second@example.com", verified=False, primary=False)
    from allauth.account.models import EmailConfirmationHMAC

    link = f"/accounts/confirm-email/{EmailConfirmationHMAC.create(added).key}/"
    assert 'name="password"' in Browser().get(link).content.decode()
    signed_in = Browser()
    signed_in.force_login(frodo)
    assert 'name="password"' not in signed_in.get(link).content.decode()
    signed_in.post(link)
    added.refresh_from_db()
    assert added.verified


def test_an_account_with_no_password_is_sent_to_sign_in_first():
    from allauth.account.models import EmailAddress, EmailConfirmationHMAC

    user = User.objects.create_user(username="discordian", password=None)
    address = EmailAddress.objects.create(user=user, email="d@example.com", verified=False, primary=True)
    link = f"/accounts/confirm-email/{EmailConfirmationHMAC.create(address).key}/"
    browser = Browser()
    page = browser.get(link).content.decode()
    assert "first sign in to <strong>discordian</strong>" in page and 'name="password"' not in page
    assert 'href="/accounts/login/?next=%2Faccounts%2Fconfirm-email%2F' in page
    browser.post(link, {"password": ""})
    address.refresh_from_db()
    assert not address.verified


def test_the_email_box_at_social_sign_up_cannot_be_changed_when_the_provider_gave_the_address():
    from allauth.account.models import EmailAddress

    from tests.helpers import dummy_login

    mallory = Browser()
    form = dummy_login(mallory, 11, "mallory@example.com", verified=False)
    page = mallory.get(form["Location"]).content.decode()
    box = re.search(r'<input[^>]*name="email"[^>]*>', page).group(0)
    assert "disabled" in box and 'value="mallory@example.com"' in box
    assert "From Dummy. You can add other addresses once the account exists." in page
    mallory.post(form["Location"], {"username": "mallory", "display_name": "Mallory", "email": "victim@example.org"})
    assert list(EmailAddress.objects.values_list("email", flat=True)) == ["mallory@example.com"]


# --- Small things from the re-walk ---------------------------------------------------------

def test_a_form_sent_back_as_too_quick_still_has_its_passwords(client, settings):
    """U2-03: "press Register again" then answered "This field is required." twice."""
    settings.SIGNUP_MIN_SECONDS = 2
    page = client.get("/accounts/signup/").content.decode()
    stamp = re.search(r'name="rendered" value="([^"]+)"', page).group(1)
    data = {"username": "Frodo", "email": "frodo@example.com", "display_name": "Frodo", "password1": PASSWORD, "password2": PASSWORD, "rendered": stamp}
    back = client.post("/accounts/signup/", data).content.decode()
    assert "That was quick!" in back
    for name in ("password1", "password2"):
        assert f'value="{PASSWORD}"' in re.search(rf'<input[^>]*name="{name}"[^>]*>', back).group(0)
    # With something really wrong, the passwords are emptied as ever
    back = client.post("/accounts/signup/", {**data, "username": "x"}).content.decode()
    assert "value=" not in re.search(r'<input[^>]*name="password1"[^>]*>', back).group(0)


def test_registering_into_an_app_leaves_no_notices_to_turn_up_later():
    """U2-02: "Successfully signed in" and "You have confirmed" were queued on the way
    through to the app and shown days later on some page of the account site."""
    from django.contrib.messages import get_messages

    from tests.test_verification_code import ENTER, code_in, on_the_way_into_an_app

    browser, request = on_the_way_into_an_app()
    browser.get("/accounts/confirm-email/")  # the waiting page, which shows "email sent"
    done = browser.post(ENTER, {"code": code_in(mail.outbox[-1])})
    assert done.status_code == 302
    assert [str(m) for m in get_messages(done.wsgi_request)] == []
    page = browser.get("/").content.decode()
    assert "Successfully signed in" not in page and "You have confirmed" not in page
    # ...and Back to the waiting page finds nothing to wait for
    assert browser.get("/accounts/confirm-email/")["Location"] == "/"


def test_a_mail_held_back_by_the_days_allowance_is_said_so_on_the_page(client, settings, caplog):
    """S-09: the page said "look in your spam folder" for a mail that was never sent."""
    settings.MAIL_CAUSED_PER_ADDRESS = (1, 86400)
    make_user()
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    assert len(mail.outbox) == 1
    for email in ("frodo@example.com", "nobody@example.com"):  # the same, account or none
        page = client.post("/accounts/password/reset/", {"email": email}, follow=True).content.decode()
        assert "No email was sent: too many have been asked for from your network today." in page
    assert len(mail.outbox) == 1
    assert "has caused too much mail today" in caplog.text


def test_no_template_comment_runs_over_a_line_end_and_onto_the_page():
    """A {# comment #} that spans lines is not a comment to Django: it is printed."""
    from pathlib import Path

    from django.conf import settings

    spilled = [
        f"{path.name}:{n}" for path in Path(settings.BASE_DIR, "templates").rglob("*.*")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if "{#" in line and "#}" not in line.split("{#", 1)[1]
    ]
    assert not spilled
