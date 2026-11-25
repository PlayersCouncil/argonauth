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
