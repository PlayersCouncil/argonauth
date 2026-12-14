"""Third audit pass, sign-in: the wait claimed before the hash (Q-01), browsers recognised
for an account (Ketura's Decision 8), ten wrong passwords a minute per address (Decision 10),
every password check counted per address (Q-09), and the wait as a person meets it (U3-01,
U3-10, M3-04)."""
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.hashers import check_password as real_check
from django.contrib.auth.hashers import make_password as real_make
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import Client as Browser
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts import recognised, signout, throttle
from accounts.models import RecognisedBrowser, User
from argonauth import ratelimit
from tests.helpers import PASSWORD, dummy_login, make_user, sign_up, verify_latest

pytestmark = pytest.mark.django_db
WRONG = "not the password at all"
HOME, ELSEWHERE = "198.51.100.1", "203.0.113.9"
COOKIE = django_settings.RECOGNISED_COOKIE_NAME


def answer(response):
    """"in", "wrong", ("network", N), or N: the seconds a refusal says to wait."""
    if response.status_code == 302:
        return "in"
    text = response.content.decode()
    told = re.search(r"Too many (?:wrong passwords|sign-ins) have come from your network\. Try again in (\d+) seconds?", text)
    if told:
        return ("network", int(told.group(1)))
    told = re.search(r"Too many wrong passwords\. Try again in (\d+) seconds?", text)
    return int(told.group(1)) if told else "wrong"


def guess(login, ip=HOME, password=WRONG, browser=None):
    browser = browser or Browser(REMOTE_ADDR=ip)
    return answer(browser.post("/accounts/login/", {"login": login, "password": password}))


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


def request_from(ip, **cookies):
    request = RequestFactory().post("/accounts/login/", REMOTE_ADDR=ip)
    request.COOKIES.update(cookies)
    return request


def recognised_browser(user, ip=HOME):
    """A browser that has signed in to `user` and signed out again: it keeps its cookie."""
    browser = Browser(REMOTE_ADDR=ip)
    assert guess(user.username, password=PASSWORD, browser=browser) == "in"
    assert browser.cookies[COOKIE].value
    browser.post("/accounts/logout/")
    assert "_auth_user_id" not in browser.session
    return browser


def hold_from_everywhere(name, settings):
    """Q-01's end state, reached quickly: the name's ceiling from everywhere is passed."""
    settings.PASSWORD_WRONG_ANYWHERE = (6, 3600)
    for n in range(3):
        for _ in range(3):
            guess(name, ip=f"10.9.{n}.1")
    assert guess(name, ip="10.9.200.1", password=PASSWORD) == 60  # a fresh browser with the right password


# --- Q-01: the attempt is claimed before the hash ---------------------------------------------

def test_attempts_taken_together_before_either_is_checked_see_each_other():
    """Deterministic stand-in for simultaneous requests: each attempt is taken (throttle.begin)
    before any of them is hashed, as four worker threads would."""
    me = request_from(HOME)
    name = {"username": "frodo"}
    # Fresh: a burst of three is never refused or made to wait...
    burst = [throttle.begin(me, name) for _ in range(3)]
    # ...and a fourth, sent with them, is refused before any hashing, the third having started a wait
    with pytest.raises(throttle.Waiting) as refused:
        throttle.begin(me, name)
    assert refused.value.seconds == 1 and not refused.value.network
    assert [attempt.wrong() for attempt in burst][-1] == 1
    assert ratelimit.used(throttle.FAILS, f"frodo\0{HOME}") == 3  # the refused one was not counted
    # As the wait runs out, of two taken together only one is checked
    with later(1.5):
        first = throttle.begin(me, name)
        with pytest.raises(throttle.Waiting) as refused:
            throttle.begin(me, name)
        assert refused.value.seconds == 2
        assert first.wrong() == 2


def test_a_burst_cannot_pass_the_network_count_or_the_ceiling_from_everywhere(settings):
    settings.LOGIN_FAILURES_PER_ADDRESS = (3, 60)
    me = request_from(HOME)
    taken = [throttle.begin(me, {"username": f"name{n}"}) for n in range(3)]
    with pytest.raises(throttle.Waiting) as refused:
        throttle.begin(me, {"username": "name9"})
    assert refused.value.network
    # The name claim that the network count refused was given back: name9 has nothing counted
    assert ratelimit.used(throttle.FAILS, f"name9\0{HOME}") == 0
    [attempt.wrong() for attempt in taken]

    settings.PASSWORD_WRONG_ANYWHERE = (2, 3600)
    together = [throttle.begin(request_from(f"10.0.0.{n}"), {"username": "sam"}) for n in range(3)]
    with pytest.raises(throttle.Waiting) as refused:
        throttle.begin(request_from("10.0.0.99"), {"username": "sam"})
    assert refused.value.seconds == 60
    [attempt.wrong() for attempt in together]


def test_a_refusal_is_not_counted_and_does_not_lengthen_the_wait():
    make_user()
    for _ in range(3):
        guess("frodo")
    with counting_hashes() as hashed:
        assert [guess("frodo") for _ in range(10)] == [1] * 10
    assert not hashed
    with later(1.5):
        assert guess("frodo") == "wrong"  # checked: the wait had not grown


def test_the_right_password_gives_back_what_it_took_from_the_network_count(settings):
    settings.LOGIN_FAILURES_PER_ADDRESS = (3, 60)
    make_user()
    for _ in range(5):
        assert guess("frodo", password=PASSWORD) == "in"
    assert ratelimit.used(throttle.FROM_ADDRESS, HOME) == 0
    assert [guess(f"x{n}") for n in range(4)] == ["wrong"] * 3 + [("network", 60)]


@pytest.mark.skipif(os.environ.get("ARGONAUTH_DB_ENGINE") != "mariadb", reason="needs MariaDB: SQLite does not serve requests at once")
@pytest.mark.django_db(transaction=True)
def test_four_requests_at_once_as_the_wait_runs_out_are_checked_once_on_mariadb(settings):
    """Real threads against a real database (ARGONAUTH_DB_ENGINE=mariadb)."""
    assert connection.vendor == "mysql"
    make_user()
    for _ in range(3):
        guess("frodo")
    time.sleep(1.2)
    go, out, hashed = threading.Barrier(4), [], []

    def slow_check(*args, **kwargs):
        hashed.append(1)
        time.sleep(0.3)
        return real_check(*args, **kwargs)

    def one():
        browser = Browser(REMOTE_ADDR=HOME)
        go.wait()
        out.append(guess("frodo", browser=browser))
        connection.close()

    with mock.patch("django.contrib.auth.base_user.check_password", side_effect=slow_check):
        threads = [threading.Thread(target=one) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
    assert out.count("wrong") == 1 and len(hashed) == 1, out
    # and a fresh burst of three, for another name, is all checked
    out.clear()
    go = threading.Barrier(3)

    def fresh():
        browser = Browser(REMOTE_ADDR=ELSEWHERE)
        go.wait()
        out.append(guess("sam", browser=browser))
        connection.close()

    threads = [threading.Thread(target=fresh) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert out == ["wrong"] * 3


# --- Decision 10 and Q-09 -----------------------------------------------------------------------

def test_ten_wrong_passwords_a_minute_from_one_address():
    assert django_settings.LOGIN_FAILURES_PER_ADDRESS == (10 * django_settings.RATE_LIMIT_SCALE, 60)
    assert [guess(f"name{n}") for n in range(11)] == ["wrong"] * 10 + [("network", 60)]


def test_right_passwords_are_counted_per_address_too_but_never_reach_a_room_signing_in(settings):
    """Q-09. Ten password checks a minute from one address (Ketura, 2026-11-25: sixty was
    far more than the site's whole traffic could send from one place). Ten people behind
    one address can sign in within the same minute; the eleventh is asked to wait, and one
    address with accounts of its own cannot keep the server hashing."""
    assert django_settings.PASSWORD_CHECKS_PER_ADDRESS == (10 * django_settings.RATE_LIMIT_SCALE, 60)
    for n in range(11):
        make_user(f"player{n}")
    assert [guess(f"player{n}", password=PASSWORD) for n in range(11)] == ["in"] * 10 + [("network", 60)]
    # A signed-in session is held instead by the ceiling of its own (Decision 16)
    settings.SIGNED_IN_PASSWORD_CHECKS_PER_ADDRESS = (3, 60)
    me = make_user("mallory")
    browser = Browser(REMOTE_ADDR=ELSEWHERE)
    browser.force_login(me)
    pw = [PASSWORD, "another long pass phrase"]
    with counting_hashes() as hashed:
        answers = [
            browser.post("/accounts/password/change/", {"oldpassword": pw[n % 2], "password1": pw[(n + 1) % 2], "password2": pw[(n + 1) % 2]})
            for n in range(4)
        ]
    assert [r.status_code for r in answers] == [302, 302, 302, 200]
    assert "Too many passwords have been checked from your network" in answers[-1].content.decode()  # none were wrong (W-07, U5-07)
    assert len(hashed) == 3  # the fourth was refused before its hash


def test_a_password_change_checks_the_old_password_once():
    frodo = make_user()
    browser = Browser(REMOTE_ADDR=HOME)
    browser.force_login(frodo)
    made = []
    with counting_hashes() as checked, mock.patch("django.contrib.auth.base_user.make_password", side_effect=lambda *a, **k: made.append(1) or real_make(*a, **k)):
        new = "a brand new pass phrase"
        assert browser.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}).status_code == 302
    assert len(checked) == 1 and len(made) == 1


# --- Decision 8: a browser that has signed in before ---------------------------------------------

def test_the_cookie_is_set_when_a_password_sign_in_completes_and_outlives_sign_out():
    frodo = make_user()
    browser = Browser(REMOTE_ADDR=HOME)
    response = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    cookie = response.cookies[COOKIE]
    assert cookie["httponly"] and cookie["samesite"] == "Lax" and cookie["path"] == "/"
    assert int(cookie["max-age"]) == 365 * 24 * 60 * 60
    row = RecognisedBrowser.objects.get(user=frodo)
    assert cookie.value not in row.digest and len(row.digest) == 64  # only a digest is kept
    browser.post("/accounts/logout/")
    assert browser.cookies[COOKIE].value == cookie.value
    # A wrong password sets nothing; a stranger's browser has nothing
    assert COOKIE not in Browser().post("/accounts/login/", {"login": "frodo", "password": WRONG}).cookies


def test_the_cookie_is_renewed_at_each_sign_in_and_kept_to_ten_an_account():
    frodo = make_user()
    browser = recognised_browser(frodo)
    token = browser.cookies[COOKIE].value
    with later(3600):
        response = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert response.cookies[COOKIE].value == token  # the same token, set again for another year
    assert RecognisedBrowser.objects.get(user=frodo).last_used > RecognisedBrowser.objects.get(user=frodo).made
    for n in range(12):
        with later(7200 + 61 * n):  # a minute apart: these all come from one address
            recognised_browser(frodo)
    assert RecognisedBrowser.objects.filter(user=frodo).count() == 10
    assert not RecognisedBrowser.objects.filter(digest=recognised._digest(token)).exists()  # the oldest went


def test_over_https_the_cookie_is_a_host_cookie_named_like_the_others():
    from tests.test_settings import PROD, load

    def name(**env):
        out = load({**PROD, **env}, "import django; from django.conf import settings as s; django.setup(); print(s.RECOGNISED_COOKIE_NAME)")
        assert out.returncode == 0, out.stderr
        return out.stdout.strip()

    assert name() == "__Host-recognised"
    assert name(ARGONAUTH_INSTANCE="argonauth_dev") == "__Host-argonauth_dev_recognised"
    assert name(ARGONAUTH_LOCAL="1", ARGONAUTH_SITE_URL="http://localhost:1630") == "recognised"


def test_the_cookie_is_secure_when_the_site_is_https(settings):
    settings.SESSION_COOKIE_SECURE = True
    make_user()
    response = Browser().post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert response.cookies[COOKIE]["secure"]


def test_with_two_factor_the_cookie_waits_for_the_second_step():
    """Django's user_logged_in, which sets it, is sent only once the sign-in is complete."""
    from tests.test_audit_limits import totp_for

    frodo = make_user()
    code = totp_for(frodo)
    browser = Browser()
    step = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    assert step.status_code == 302 and "2fa" in step["Location"]
    assert COOKIE not in step.cookies and not RecognisedBrowser.objects.exists()
    done = browser.post(step["Location"], {"code": code()})
    assert done.status_code == 302 and COOKIE in done.cookies
    assert RecognisedBrowser.objects.get().user == frodo


def test_a_provider_sign_in_and_a_confirmation_in_the_registering_browser_set_it_too():
    browser = Browser()
    assert dummy_login(browser, 41, "gandalf@example.com").status_code == 302
    browser.post("/accounts/3rdparty/signup/", {"username": "gandalf", "display_name": "Gandalf"})
    assert browser.session.get("_auth_user_id") and COOKIE in browser.cookies
    registering = Browser()
    sign_up(registering)
    assert COOKIE not in registering.cookies
    verify_latest(registering)
    assert "_auth_user_id" in registering.session and COOKIE in registering.cookies


def test_a_recognised_browser_is_not_held_by_the_ceiling_from_everywhere_but_waits_its_own_way(settings):
    frodo = make_user()
    mine = recognised_browser(frodo)
    hold_from_everywhere("frodo", settings)
    # Its own wait: three free tries, then 1, 2, 4 ... counted against the browser, claimed first
    assert [guess("frodo", browser=mine) for _ in range(3)] == ["wrong"] * 3
    with counting_hashes() as hashed:
        assert guess("frodo", password=PASSWORD, browser=mine) == 1
    assert not hashed
    with later(1.5):
        assert guess("frodo", password=PASSWORD, browser=mine) == "in"


def test_a_stolen_token_buys_its_own_wait_at_one_account_from_anywhere():
    frodo = make_user()
    token = recognised_browser(frodo).cookies[COOKIE].value
    thief = [Browser(REMOTE_ADDR=f"10.7.0.{n}") for n in range(5)]
    for browser in thief:
        browser.cookies[COOKIE] = token
    assert [guess("frodo", browser=b) for b in thief] == ["wrong", "wrong", "wrong", 1, 1]


def test_a_token_does_nothing_for_another_accounts_name_or_a_name_nobody_has(settings):
    frodo = make_user()
    make_user("sam")
    token = recognised_browser(frodo).cookies[COOKIE].value
    hold_from_everywhere("sam", settings)
    for_frodo = Browser(REMOTE_ADDR=HOME)
    for_frodo.cookies[COOKIE] = token
    assert guess("sam", password=PASSWORD, browser=for_frodo) == 60
    # A name nobody has waits as it would in any browser
    assert [guess("nobody_at_all", browser=for_frodo) for _ in range(5)] == ["wrong"] * 3 + [1, 1]


@pytest.mark.parametrize("cookie", [None, "frodo", "forgotten"])
def test_a_registered_and_an_unregistered_name_read_the_same_and_cost_the_same(cookie):
    """Whatever the browser carries: no cookie, a token for another account, a token nobody
    has any more. Same words, same status, and the same database work before the hash."""
    frodo = make_user()
    make_user("sam")
    token = {"frodo": recognised_browser(frodo).cookies[COOKIE].value, "forgotten": "no-such-token", None: None}[cookie]
    pages, queries = {}, {}
    for name in ("sam", "nobody_at_all"):
        browser = Browser(REMOTE_ADDR=f"198.51.100.{len(name)}")
        if token:
            browser.cookies[COOKIE] = token
        browser.get("/accounts/login/")
        request = request_from(HOME, **({COOKIE: token} if token else {}))
        request.user = mock.Mock(is_authenticated=False)
        with CaptureQueriesContext(connection) as seen:
            recognised.key_for(request, name)
        queries[name] = len(seen)
        posts = [browser.post("/accounts/login/", {"login": name, "password": WRONG}) for _ in range(5)]
        pages[name] = [
            (r.status_code, re.sub(r'value="[^"]{20,}"', "", r.content.decode()).replace(name, "NAME")) for r in posts
        ]
    assert pages["sam"] == pages["nobody_at_all"]
    assert queries["sam"] == queries["nobody_at_all"] == (0 if cookie is None else 1 if cookie == "forgotten" else 2)


def test_the_token_is_not_a_sign_in_not_confirm_its_you_and_not_the_registering_browser():
    from allauth.account.models import EmailAddress, EmailConfirmationHMAC

    frodo = make_user()
    browser = recognised_browser(frodo)
    assert browser.get("/")["Location"].startswith("/accounts/login/")  # not signed in by it
    # "Confirm It's You": signed in long ago, the cookie does not stand in for the password
    browser.force_login(frodo)
    session = browser.session
    session["account_authentication_methods"] = [{"method": "password", "at": time.time() - 3600}]
    session.save()
    asked = browser.post("/accounts/email/", {"action_add": "", "email": "third@example.com"})
    assert asked.status_code == 302 and "/accounts/reauthenticate/" in asked["Location"]
    # The registering browser (Decision 2): a confirmation link opened with only the cookie asks for the password
    added = EmailAddress.objects.create(user=frodo, email="second@example.com", verified=False, primary=False)
    link = f"/accounts/confirm-email/{EmailConfirmationHMAC.create(added).key}/"
    browser.post("/accounts/logout/")
    assert COOKIE in browser.cookies
    assert 'name="password"' in browser.get(link).content.decode()
    browser.post(link)
    added.refresh_from_db()
    assert not added.verified


def test_signed_in_the_ceiling_never_refuses_confirm_its_you_or_change_password(settings):
    frodo = make_user()
    me = Browser(REMOTE_ADDR=ELSEWHERE)
    me.force_login(frodo)  # signed in by any route; no recognition cookie in this browser
    hold_from_everywhere("frodo", settings)
    assert me.post("/accounts/reauthenticate/?next=/accounts/email/", {"password": PASSWORD}).status_code == 302
    new = "a brand new pass phrase"
    assert me.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}).status_code == 302


def _forgotten(user):
    return not RecognisedBrowser.objects.filter(user=user).exists()


@pytest.mark.parametrize("how", ["changed", "reset", "admin_set", "admin_off", "switched_off", "erased", "end_all_sessions", "remedy"])
def test_every_token_of_the_account_is_forgotten(how, client):
    from accounts import admin_actions, erasure

    frodo = make_user()
    sam = make_user("sam")
    recognised_browser(frodo)
    recognised_browser(frodo, ip=ELSEWHERE)
    recognised_browser(sam)
    if how == "changed":
        client.force_login(frodo)
        new = "a brand new pass phrase"
        assert client.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}).status_code == 302
    elif how == "reset":
        client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
        link = re.search(r"https?://\S+/accounts/password/reset/key/\S+", mail.outbox[-1].body).group(0)
        page = client.get(link, follow=True)
        new = "a brand new pass phrase"
        assert client.post(page.redirect_chain[-1][0], {"password1": new, "password2": new}).status_code == 302
    elif how in ("admin_set", "admin_off"):
        if how == "admin_set":
            frodo.set_password("set by an admin today")
        else:
            frodo.set_unusable_password()
        frodo.save()
        admin_actions.password_form_used(frodo, "admin:root")
    elif how == "switched_off":
        frodo.is_active = False
        frodo.save()
    elif how == "erased":
        erasure.erase(frodo)
    elif how == "end_all_sessions":
        call_command("end_all_sessions", "--yes", stdout=open(os.devnull, "w"))
        assert not RecognisedBrowser.objects.exists()
        return
    elif how == "remedy":
        signout.everywhere(frodo)
    assert _forgotten(frodo)
    assert RecognisedBrowser.objects.filter(user=sam).count() == 1


def test_housekeeping_drops_tokens_unused_for_a_year():
    frodo = make_user()
    recognised_browser(frodo)
    with later(200 * 86400):
        recognised_browser(frodo)
    with later(400 * 86400):
        call_command("housekeeping", stdout=open(os.devnull, "w"))
    assert RecognisedBrowser.objects.filter(user=frodo).count() == 1


def test_end_to_end_the_owners_browser_gets_in_while_the_name_is_held_from_everywhere(settings):
    """Decision 8's last bullet: Q-01's attack run until the username is held from everywhere."""
    frodo = make_user()
    owners = recognised_browser(frodo, ip="192.0.2.50")
    elsewhere = Browser(REMOTE_ADDR="192.0.2.77")
    elsewhere.force_login(frodo)  # the owner, signed in on another device
    settings.PASSWORD_WRONG_ANYWHERE = (20, 3600)
    attacker = "198.18.66.6"
    second = 0
    while True:
        with later(second):
            for _ in range(4):  # a burst of four each second, from one address...
                guess("frodo", ip=attacker)
            guess("frodo", ip=f"198.18.{second % 200}.1")  # ...and others
            if throttle.seconds_to_wait(request_from("192.0.2.99"), {"username": "frodo"}) == 60:  # held from everywhere
                break
        second += 1
        assert second < 600
    with later(second):
        assert guess("frodo", password=PASSWORD, browser=owners) == "in"  # at the first try
        assert guess("frodo", ip="192.0.2.98", password=PASSWORD) == 60  # while a fresh browser still is
        page = elsewhere.post("/accounts/reauthenticate/?next=/accounts/email/", {"password": PASSWORD})
        assert page.status_code == 302


def test_one_address_alone_can_no_longer_reach_the_ceiling():
    """Q-01 at production numbers: four at once every ten seconds, for two hours, from one
    address. Both clocks move (the wait's, and the one allauth's own 30 a minute per address
    reads), so that what bounds the guesses is the wait itself: with allauth's clock left
    still, its limit answered 429 to nearly every request and this passed with the wait
    removed (fourth pass). About 67 an hour, as one at a time would get; without the wait,
    every one of the 1,440 an hour would be checked."""
    make_user()
    clock, per_hour = 0, [0, 0]
    with counting_hashes() as hashed:
        while clock < 2 * 3600:
            with later(clock), mock.patch("time.time", return_value=timezone.now().timestamp()):
                before = len(hashed)
                pages = [Browser(REMOTE_ADDR="198.18.70.1").post("/accounts/login/", {"login": "frodo", "password": WRONG}) for _ in range(4)]
                per_hour[clock // 3600] += len(hashed) - before
                assert {page.status_code for page in pages} == {200}  # never allauth's 429: the wait answered
            clock += 10
    assert all(55 <= n <= 75 for n in per_hour), per_hour
    assert guess("frodo", ip=ELSEWHERE, password=PASSWORD) == "in"


# --- U3-01, M3-04, U3-10: the wait as a person meets it ------------------------------------------

def test_the_wrong_password_that_starts_a_wait_says_so_at_once():
    make_user()
    browser = Browser(REMOTE_ADDR=HOME)
    pages = [browser.post("/accounts/login/", {"login": "frodo", "password": WRONG}).content.decode() for _ in range(3)]
    assert "Try again in" not in pages[0] + pages[1]
    assert "That username or password is not correct. Try again in 1 second." in pages[2]
    assert 'data-countdown="1"' in pages[2] and 'data-countdown-words="0 seconds|1 second"' in pages[2]
    assert "Try again in" not in pages[0] and 'data-countdown' not in pages[0]


def test_a_refusal_says_the_password_was_not_checked_counts_down_and_keeps_the_username():
    make_user()
    for _ in range(3):
        guess("frodo")
    page = Browser(REMOTE_ADDR=HOME).post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).content.decode()
    assert "We haven&#x27;t checked that password. Too many wrong passwords. Try again in 1 second" in page
    button = re.search(r'<button type="submit"[^>]*>', page.split("<main", 1)[1]).group(0)
    assert 'data-countdown="1"' in button and 'data-countdown-words="0 seconds|1 second"' in button
    assert 'value="frodo"' in re.search(r'<input[^>]*name="login"[^>]*>', page).group(0)


def test_change_password_says_a_wrong_current_password_was_wrong():
    frodo = make_user()
    browser = Browser(REMOTE_ADDR=HOME)
    browser.force_login(frodo)
    new = "a brand new pass phrase"
    page = browser.post("/accounts/password/change/", {"oldpassword": WRONG, "password1": new, "password2": new}).content.decode()
    assert "That isn&#x27;t your current password." in page and "Please type your current password" not in page


def test_the_countdown_is_the_shared_component_and_no_inline_script():
    from pathlib import Path

    script = (Path(django_settings.BASE_DIR) / "static" / "argonauth.js").read_text()
    assert script.count('querySelectorAll("button[data-countdown]")') == 1 and "countdownWords" in script
    for name in ("login", "password_change", "reauthenticate"):
        assert "<script" not in (Path(django_settings.BASE_DIR) / "templates" / "account" / f"{name}.html").read_text()
