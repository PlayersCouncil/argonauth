"""The 2026-11-23 audit: limits, lockouts and what a sign-in costs (R-01, R-02, R-03,
R-09, R-10, R-11, R-16, R-17, R-25, R-26). Each test is named for what must stay true."""
import re
import time
from datetime import timedelta
from pathlib import Path
from unittest import mock

import pytest
from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.test import Client as Browser
from django.utils import timezone

from argonauth import ratelimit
from tests.helpers import PASSWORD, basic, make_client, make_user

pytestmark = pytest.mark.django_db
ROOT = Path(settings.BASE_DIR).parent
WRONG = "not the password at all"


def guess(login, ip="198.51.100.1", password=WRONG):
    response = Browser(REMOTE_ADDR=ip).post("/accounts/login/", {"login": login, "password": password})
    if response.status_code == 302:
        return "in"
    return "locked" if "Too many wrong passwords" in response.content.decode() else "wrong"


def totp_for(user):
    from allauth.mfa.totp.internal import auth as totp

    secret = totp.generate_totp_secret()
    totp.TOTP.activate(user, secret)
    return lambda: totp.format_hotp_value(totp.hotp_value(secret, next(totp.yield_hotp_counters_from_time())))


# --- R-01: what a password check costs ------------------------------------------------

def test_every_request_thread_can_hash_at_once_inside_the_containers_memory():
    from argonauth import settings as production
    from django.utils.module_loading import import_string

    hasher = import_string(production.PASSWORD_HASHERS[0])
    threads = int(re.search(r"--threads (\d+)", (ROOT / "docker/entrypoint.sh").read_text()).group(1))
    amount, unit = re.search(r"argonauth:.*?mem_limit:\s*(\d+)([mg])", (ROOT / "docker/docker-compose.yml").read_text(), re.S).groups()
    limit = int(amount) * {"m": 1, "g": 1024}[unit]
    idle = 150  # MiB: gunicorn's master and one loaded worker (the audit measured 100; 150 was seen after a burst)
    assert idle + threads * hasher.memory_cost / 1024 <= limit * 0.75
    # Never below OWASP's floor for Argon2id
    assert hasher.memory_cost >= 19456 and hasher.time_cost >= 2


@pytest.mark.parametrize("login", ["frodo", "nobody_here", "frodo@example.com", "nobody@example.com"])
def test_a_wrong_password_is_hashed_exactly_once(login):
    from django.contrib.auth import base_user

    make_user()
    with mock.patch.object(base_user, "make_password", wraps=base_user.make_password) as made, \
         mock.patch.object(base_user, "check_password", wraps=base_user.check_password) as checked:
        assert guess(login) == "wrong"
    assert made.call_count + checked.call_count == 1


def test_wrong_client_secrets_at_the_token_endpoint_are_cut_off_per_address():
    make_client()
    form = {"grant_type": "authorization_code", "code": "x", "redirect_uri": "https://app.example/callback", "code_verifier": "x" * 43}
    limit = settings.TOKEN_CLIENT_AUTH_FAILURES[0]

    def post(ip, **extra):
        return Browser(REMOTE_ADDR=ip).post("/identity/o/api/token", {**form, **extra.pop("body", {})}, **extra).status_code

    assert [post("203.0.113.9", HTTP_AUTHORIZATION=basic(secret="wrong")) for _ in range(limit)] == [401] * limit
    assert post("203.0.113.9", HTTP_AUTHORIZATION=basic(secret="wrong")) == 429
    # The secret in the body is counted the same way, and another address is unaffected
    assert post("203.0.113.9", body={"client_id": "gemp", "client_secret": "wrong"}) == 429
    assert post("203.0.113.10", body={"client_id": "gemp", "client_secret": "wrong"}) == 401
    # The right secret is not a failed authentication (the code is bad: 400), so it is never counted
    assert post("203.0.113.10", HTTP_AUTHORIZATION=basic()) == 400


# --- R-02: the cache keeps what is still wanted ----------------------------------------

def test_the_cache_never_deletes_a_row_that_has_not_expired(settings):
    from django.core.cache import caches
    from django.db import connection

    settings.CACHES = {"default": {"BACKEND": "argonauth.cache.KeepingDatabaseCache", "LOCATION": "cache_under_test", "OPTIONS": {"MAX_ENTRIES": 5}}}
    call_command("createcachetable", verbosity=0)
    cache = caches["default"]
    try:
        cache.set("lockout", "kept", 300)
        cache.set("gone", "x", -1)
        for n in range(50):
            cache.set(f"noise{n}", n, 300)
        assert cache.get("lockout") == "kept" and cache.get("noise0") == 0
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM cache_under_test")
            assert cursor.fetchone()[0] == 52  # nothing live went (the expired row waits for a purge)
        assert cache.delete_expired() == 1  # the expired one
        cache.set("old", "x", 300)
        with connection.cursor() as cursor:
            cursor.execute("UPDATE cache_under_test SET expires = %s WHERE cache_key LIKE %s", ["2000-01-01 00:00:00", "%old"])
        assert cache.delete_expired() == 1
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE cache_under_test")


@pytest.mark.django_db(transaction=True)
def test_a_flood_of_other_sign_ins_does_not_lift_a_lockout(settings):
    """The audit's own scenario, on the cache production uses (made small, to be over its mark at once)."""
    from django.core.cache import cache
    from django.db import connection

    settings.CACHES = {"default": {"BACKEND": "argonauth.cache.KeepingDatabaseCache", "LOCATION": "flood_cache", "OPTIONS": {"MAX_ENTRIES": 20}}}
    call_command("createcachetable", verbosity=0)
    try:
        make_user()
        assert [guess("frodo", ip=f"10.0.0.{n}") for n in range(1, 7)] == ["wrong"] * 5 + ["locked"]
        for n in range(300):
            guess(f"nobody{n}", ip=f"10.1.{n // 10}.1")
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM flood_cache")
            assert cursor.fetchone()[0] > 300
        assert guess("frodo", ip="10.9.9.9", password=PASSWORD) == "locked"
    finally:
        cache.clear()
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE flood_cache")


def test_production_uses_that_cache():
    from argonauth import settings as production

    assert production.CACHES["default"]["BACKEND"] == "argonauth.cache.KeepingDatabaseCache"


# --- R-10, R-11: Argonauth's own limiter -----------------------------------------------

def test_a_limit_lasts_its_whole_period_and_then_starts_again():
    from accounts.models import RateCount

    assert [ratelimit.allow("t", "k", 3, 86400) for _ in range(5)] == [True, True, True, False, False]
    row = RateCount.objects.get()
    assert row.count == 5 and row.expires - timezone.now() > timedelta(hours=23)
    assert ratelimit.blocked("t", "k", 3, 86400) and not ratelimit.blocked("t", "other", 3, 86400)
    RateCount.objects.update(expires=timezone.now() - timedelta(seconds=1))
    assert not ratelimit.blocked("t", "k", 3, 86400)
    assert ratelimit.allow("t", "k", 3, 86400) and RateCount.objects.get().count == 1
    RateCount.objects.update(expires=timezone.now() - timedelta(seconds=1))
    assert ratelimit.delete_expired() == 1


def test_an_ipv6_customer_is_one_address():
    key = ratelimit.address_key
    assert key("2001:db8:1:2::1") == key("2001:db8:1:2:ffff:ffff:ffff:ffff") != key("2001:db8:1:3::1")
    assert key("203.0.113.7") == "203.0.113.7" and key("::ffff:203.0.113.7") == "203.0.113.7"


# --- R-09: the Link API and strangers ---------------------------------------------------

@pytest.mark.parametrize("header", [None, "Basic !!!", "Bearer x", "Basic \xff\xfe", basic("gemp", "wrong"), basic("admin: planted", "x")])
def test_link_api_calls_that_fail_to_authenticate_are_limited_and_logged_plainly(header, settings):
    from links.models import LinkEvent

    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "auth_per_ip": (3, 60)}
    make_client()
    extra = {"HTTP_AUTHORIZATION": header} if header else {}
    statuses = [Browser(REMOTE_ADDR="2001:db8:9:9::%x" % n).get("/api/v1/links/5", **extra).status_code for n in range(1, 7)]
    assert statuses == [401, 401, 401, 429, 429, 429]  # one /64, and nothing more is written once refused
    assert LinkEvent.objects.count() == 3
    # The log names a client only when there is one of that name
    assert set(LinkEvent.objects.values_list("actor", flat=True)) == ({"gemp"} if header == basic("gemp", "wrong") else {""})


def test_housekeeping_drops_old_look_ups_and_failed_calls_but_never_the_record_of_a_link():
    from links import services
    from links.models import LinkEvent

    for action in ("auth", "lookup", "assert", "admin"):
        services.record(action, "x")
    LinkEvent.objects.update(at=timezone.now() - timedelta(days=91))
    services.record("lookup", "recent")
    call_command("housekeeping")
    assert sorted(LinkEvent.objects.values_list("action", "outcome")) == [("admin", "x"), ("assert", "x"), ("lookup", "recent")]


def test_a_session_nobody_signed_in_to_is_kept_a_day_and_a_signed_in_one_thirty():
    from django.contrib.sessions.models import Session

    browser = Browser()
    browser.post("/accounts/dummy/login/?process=login")
    age = (Session.objects.get().expire_date - timezone.now()).total_seconds()
    assert age <= settings.ANONYMOUS_SESSION_AGE
    make_user()
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).status_code == 302
    browser.get("/")
    age = (Session.objects.get().expire_date - timezone.now()).total_seconds()
    assert age > 29 * 86400


# --- R-03: the lockout is the account's -------------------------------------------------

def test_username_and_every_address_share_one_lockout():
    from allauth.account.models import EmailAddress

    user = make_user()
    EmailAddress.objects.create(user=user, email="baggins@example.com", verified=True, primary=False)
    names = ["frodo", "FRODO", "frodo@example.com", "baggins@example.com", "Frodo@Example.com"]
    assert [guess(name, ip=f"198.51.100.{n}") for n, name in enumerate(names)] == ["wrong"] * 5
    for n, name in enumerate(names):
        assert guess(name, ip=f"198.51.101.{n}", password=PASSWORD) == "locked"
    assert guess("sam", ip="198.51.102.1") == "wrong"  # nobody else is affected


def test_a_name_nobody_has_locks_the_same_way():
    assert [guess("Nobody_Here", ip=f"198.51.100.{n}") for n in range(6)] == ["wrong"] * 5 + ["locked"]
    assert guess("nobody_here", ip="198.51.100.9") == "locked"


def test_a_password_reset_lifts_the_accounts_lockout(client):
    make_user()
    assert [guess("frodo", ip=f"198.51.100.{n}") for n in range(6)][-1] == "locked"
    client.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+/accounts/password/reset/key/\S+", mail.outbox[-1].body).group(0)
    page = client.get(link, follow=True)
    new = "a brand new pass phrase"
    assert client.post(page.redirect_chain[-1][0], {"password1": new, "password2": new}).status_code == 302
    assert guess("frodo", ip="198.51.100.77", password=new) == "in"


def test_wrong_passwords_from_one_address_are_cut_off_whoever_they_are_aimed_at():
    for n in range(12):
        make_user(f"victim{n}")
    mallory = make_user("mallory")
    code = totp_for(mallory)
    ip = "203.0.113.66"
    assert [guess(f"victim{n}", ip=ip) for n in range(9)] == ["wrong"] * 9
    # Finishing a two-factor sign-in of one's own does not wipe the address's count (R-25)
    browser = Browser(REMOTE_ADDR=ip)
    step = browser.post("/accounts/login/", {"login": "mallory", "password": PASSWORD})
    assert browser.post(step["Location"], {"code": code()}).status_code == 302
    assert [guess(f"victim{n}", ip=ip) for n in range(9, 12)] == ["wrong", "locked", "locked"]
    assert guess("victim11", ip="203.0.113.67") == "wrong"


# --- R-26, R-16: asking for the password again -------------------------------------------

def test_guesses_in_the_change_password_form_count_toward_the_lockout(client):
    make_user()
    client.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    new = "a brand new pass phrase"
    checked = 0
    start = time.time()
    for minute in range(4):
        with mock.patch("time.time", return_value=start + 61 * minute):
            for _ in range(5):
                page = client.post("/accounts/password/change/", {"oldpassword": WRONG, "password1": new, "password2": new})
                checked += "Too many wrong passwords" not in page.content.decode()
    assert checked == 5
    # ...and the right one still works once the lockout has run out
    with mock.patch("time.time", return_value=start + settings.LOCKOUT_SECONDS + 250):
        assert client.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}).status_code == 302


def test_an_emailed_code_replaces_the_password_only_on_an_account_without_one(client):
    client.force_login(make_user())
    assert "/accounts/reauthenticate/code/" not in client.get("/accounts/reauthenticate/?next=/accounts/email/").content.decode()
    assert client.post("/accounts/reauthenticate/code/", {"recipient": "frodo@example.com"}).status_code == 404
    assert client.post("/accounts/reauthenticate/code/confirm/", {"code": "AAAA-AAAA"}).status_code == 404
    assert not mail.outbox

    sam = make_user("sam")
    sam.set_unusable_password()
    sam.save()
    other = Browser()
    other.force_login(sam)
    assert other.post("/accounts/reauthenticate/code/", {"recipient": "sam@example.com"}).status_code == 302
    assert len(mail.outbox) == 1


def test_only_the_three_known_ways_of_proving_it_is_still_you_exist():
    assert settings.ACCOUNT_REAUTHENTICATION_METHODS == ["password", "code", "mfa"]


# --- R-17: staff pages want a code from this browser -------------------------------------

def test_a_session_older_than_the_accounts_two_factor_must_give_a_code_before_the_admin():
    root = make_user("root", is_staff=True, is_superuser=True)
    old = Browser()
    assert old.post("/accounts/login/", {"login": "root", "password": PASSWORD})["Location"] == "/"
    code = totp_for(root)  # switched on later, from somewhere else
    for path in ("/admin/", "/moderation/"):
        response = old.get(path)
        assert response.status_code == 302 and response["Location"] == f"/accounts/2fa/reauthenticate/?next={path.replace('/', '%2F')}"
    # Giving the code in this browser is enough: no need to sign out and in
    assert old.post("/accounts/2fa/reauthenticate/?next=/admin/", {"code": code()})["Location"] == "/admin/"
    assert old.get("/admin/").status_code == 200
