"""The third pass (2026-11-24), for the sign-in provider and the apps' API: a right app secret
is never refused for what other addresses send (Q-02, Decision 6), max_age read strictly (Q-19),
the token endpoint's refusals in RFC 6749's terms, the sign-out page's app name, the access
log, `client` subcommands by exact ID, display names (R-27), and the allauth internals the
provider leans on (A-11, A-13)."""
import time
from unittest import mock

import pytest
from django.core.cache import cache
from django.test import Client as Browser

from allauth.idp.oidc.models import Client

from .helpers import authorize, basic, code_from, make_client, make_user, redeem

pytestmark = pytest.mark.django_db
PROD = {"per_address": (30, 60), "per_client": (120, 60)}
APP = "203.0.113.5"
TOKEN_FORM = {"grant_type": "authorization_code", "code": "x", "redirect_uri": "https://app.example/callback", "code_verifier": "x" * 43}


def token(ip=APP, secret="s3cret", client_id="gemp"):
    return Browser(REMOTE_ADDR=ip).post("/identity/o/api/token", TOKEN_FORM, HTTP_AUTHORIZATION=basic(client_id, secret))


def lookup(ip=APP, secret="s3cret"):
    return Browser(REMOTE_ADDR=ip).get("/api/v1/links/123", HTTP_AUTHORIZATION=basic(secret=secret))


def stranger(n):
    return f"2001:db8:{n:x}::1"


def flood(at, addresses=range(4), each=30, secret="guess"):
    """Each stranger address sends its whole allowance of wrong secrets, to `at` (token or lookup)."""
    for n in addresses:
        for _ in range(each):
            at(ip=stranger(n), secret=secret)


def hashes():
    return mock.patch.object(Client, "check_secret", autospec=True, side_effect=Client.check_secret)


def accepted(response):
    # The token endpoint answers a right secret with a bad code as invalid_grant (400); the
    # Link API answers 200. Neither is a refusal of the secret.
    return response.status_code in (200, 400) and response.status_code != 401 and "Retry-After" not in response


# --- Q-02: a right secret is never refused for what other addresses send ----------------------

@pytest.mark.parametrize("at", [token, lookup], ids=["token endpoint", "link api"])
def test_a_new_secret_from_a_new_address_during_a_flood_is_accepted_every_time(settings, at):
    from oidc.clients import rotate_secret

    settings.CLIENT_SECRET_CHECKS = PROD
    make_client()
    flood(at)  # four addresses: enough to fill the per-app count many times over
    for n in range(5):
        secret = rotate_secret("gemp")
        flood(at, addresses=range(4), each=30)
        answer = at(ip=f"198.51.100.{n}", secret=secret)  # a server this app has never used
        assert accepted(answer), (n, answer.status_code, answer.content[:120])


def test_a_flood_at_one_endpoint_refuses_neither_endpoint_to_the_app(settings):
    settings.CLIENT_SECRET_CHECKS = PROD
    make_client()
    flood(token)
    assert accepted(lookup())
    cache.clear()  # what a restore does to the memory of right secrets
    flood(lookup, addresses=range(4, 8))
    assert accepted(token())
    assert accepted(lookup(ip="198.51.100.9"))


def test_a_secret_in_use_stays_remembered_however_long_it_is_used_and_is_hashed_once(settings):
    settings.CLIENT_SECRET_CHECKS = PROD
    make_client()
    start = time.time()
    with hashes() as hashed:
        for minutes in range(0, 6 * 60, 50):  # six hours, a call every 50 minutes
            with mock.patch("time.time", return_value=start + minutes * 60):
                assert accepted(lookup())
    assert hashed.call_count == 1


def test_an_app_quiet_for_a_day_is_still_remembered():
    make_client()
    assert accepted(lookup())
    with hashes() as hashed, mock.patch("time.time", return_value=time.time() + 86400):
        assert accepted(lookup())
    assert hashed.call_count == 0


def test_after_the_memory_is_emptied_the_apps_own_address_is_let_through_a_flood(settings):
    settings.CLIENT_SECRET_CHECKS = PROD
    make_client()
    assert accepted(token())
    cache.clear()
    flood(token, addresses=range(6))
    assert accepted(token())


def test_a_burst_of_right_secrets_from_the_apps_own_address_uses_up_none_of_its_allowance(settings):
    """After a restore or a rotation GEMP may send many calls at once before the first is
    remembered; none is refused, and a right secret leaves room for the address's own mistakes."""
    settings.CLIENT_SECRET_CHECKS = {"per_address": (3, 60), "per_client": (6, 60)}
    make_client()
    with mock.patch("oidc.clients.is_remembered", return_value=False):  # as if all arrived together
        assert all(accepted(token()) for _ in range(10))
    assert [token(secret="stale").status_code for _ in range(4)] == [401, 401, 401, 429]


def test_strangers_who_have_been_wrong_are_held_to_the_per_app_count(settings):
    settings.CLIENT_SECRET_CHECKS = {"per_address": (30, 60), "per_client": (20, 60)}
    make_client()
    with hashes() as hashed:
        statuses = [token(ip=stranger(n), secret="guess").status_code for n in range(4) for _ in range(30)]
    # The first address fills the per-app 20; the other three get their first check each,
    # which an address new to the app is always given, and nothing more
    assert hashed.call_count == 20 + 3
    assert statuses.count(429) == 120 - 23


def test_a_refusal_says_how_long_is_actually_left(settings):
    from accounts.models import RateCount
    from django.utils import timezone
    from datetime import timedelta

    settings.CLIENT_SECRET_CHECKS = {"per_address": (1, 60), "per_client": (120, 60)}
    make_client()
    token(secret="guess")
    first = token(secret="guess")
    assert first.status_code == 429 and 59 <= int(first["Retry-After"]) <= 60
    RateCount.objects.update(expires=timezone.now() + timedelta(seconds=7))
    later = token(secret="guess")
    assert later.status_code == 429 and 1 <= int(later["Retry-After"]) <= 7
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "per_client": (1, 60)}
    lookup()
    lookup()
    RateCount.objects.update(expires=timezone.now() + timedelta(seconds=5))
    refused = lookup()
    assert refused.status_code == 429 and 1 <= int(refused["Retry-After"]) <= 5


# --- The token endpoint's refusals, in RFC 6749's terms --------------------------------------

def test_too_many_wrong_secrets_is_429_with_a_section_5_2_error_code(settings):
    settings.CLIENT_SECRET_CHECKS = {"per_address": (1, 60), "per_client": (120, 60)}
    make_client()
    token(secret="guess")
    refused = token(secret="guess")
    assert refused.status_code == 429 and refused.json()["error"] == "invalid_request"
    assert refused["Retry-After"].isdigit()


@pytest.mark.parametrize("how", ["basic", "body"])
def test_a_wrong_secret_is_challenged_with_basic_never_bearer(how):
    make_client()
    if how == "basic":
        answer = token(secret="guess")
    else:
        answer = Browser().post("/identity/o/api/token", {**TOKEN_FORM, "client_id": "gemp", "client_secret": "guess"})
    assert answer.status_code == 401 and answer.json()["error"] == "invalid_client"
    assert answer["WWW-Authenticate"].startswith("Basic ")


def test_a_real_sign_in_is_unchanged():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser)
    answer = redeem(Browser(), code_from(response), verifier)
    assert answer.status_code == 200 and "id_token" in answer.json()


# --- Q-19: max_age is read strictly ------------------------------------------------------------

@pytest.mark.parametrize("value", ["²", "٣", "-1", "+300", " 300", "1.5", "abc", "1" * 11, "３００"])
@pytest.mark.parametrize("signed_in", [True, False])
def test_a_max_age_that_is_not_plain_digits_is_refused_to_the_app(value, signed_in):
    from urllib.parse import parse_qs, urlsplit

    make_client()
    browser = Browser()
    if signed_in:
        browser.force_login(make_user())
    response, _ = authorize(browser, max_age=value)
    assert response.status_code == 302
    where = urlsplit(response["Location"])
    assert where.netloc == "app.example"
    answer = parse_qs(where.query)
    assert answer["error"] == ["invalid_request"] and answer["state"] == ["st4te"] and "code" not in answer


@pytest.mark.parametrize("value", ["", "0", "300", "0300"])
def test_a_plain_max_age_or_none_still_works(value):
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, _ = authorize(browser, max_age=value)
    assert response.status_code == 302 and "error=" not in response["Location"]


# --- The sign-out page names an app only for the person's own token (N3-T4-04) -----------------

def _id_token(user, client_id="gemp"):
    from .helpers import sign_in_app

    return sign_in_app(user, client_id=client_id, scope="openid profile")["id_token"]


def _sign_out_app():
    from oidc.clients import save_client

    save_client(client_id="gemp", name="GEMP", redirect_uris=["https://app.example/callback"],
                post_logout_uris=["https://app.example/out"], secret="s3cret")


def test_someone_elses_id_token_gets_the_neutral_sign_out_page():
    _sign_out_app()
    hint = _id_token(make_user("frodo"))
    sam = Browser()
    sam.force_login(make_user("sam"))
    page = sam.get("/identity/o/logout", {"id_token_hint": hint, "post_logout_redirect_uri": "https://app.example/out"})
    text = page.content.decode()
    assert page.status_code == 200 and "has signed you out" not in text and "GEMP" not in text
    assert "Sign out of your Player" in text
    assert sam.get("/").wsgi_request.user.username == "sam"  # still signed in, asked


def test_the_persons_own_old_id_token_still_signs_them_out_at_once():
    """Decision 5 stands."""
    _sign_out_app()
    frodo = make_user("frodo")
    hint = _id_token(frodo)
    browser = Browser()
    browser.force_login(frodo)
    with mock.patch("time.time", return_value=time.time() + 30 * 86400):  # long expired
        answer = browser.get("/identity/o/logout", {"id_token_hint": hint, "post_logout_redirect_uri": "https://app.example/out"})
    assert answer.status_code == 302 and answer["Location"].startswith("https://app.example/out")
    assert not browser.get("/").wsgi_request.user.is_authenticated


def test_the_app_is_named_for_the_persons_own_token():
    from django.test import RequestFactory

    from oidc.views import asking_app

    _sign_out_app()
    frodo, sam = make_user("frodo"), make_user("sam")
    hint = _id_token(frodo)
    for user, named in ((frodo, "GEMP"), (sam, "")):
        request = RequestFactory().get("/identity/o/logout", {"id_token_hint": hint})
        request.user = user
        assert asking_app(request) == named


# --- The app's access log blanks secret-bearing paths however they are spelled -----------------

@pytest.mark.parametrize("line,logged", [
    ("GET /identity/o/%6cogout?id_token_hint=eyJ.x.y HTTP/1.1", "GET /identity/o/%6cogout?- HTTP/1.1"),
    ("GET /identity/o/%6C%6F%67%6F%75%74?id_token_hint=eyJ HTTP/1.1", "GET /identity/o/%6C%6F%67%6F%75%74?- HTTP/1.1"),
    ("GET //identity//o/./logout?id_token_hint=eyJ HTTP/1.1", "GET //identity//o/./logout?- HTTP/1.1"),
    ("GET /identity/o/logout/?id_token_hint=eyJ HTTP/1.1", "GET /identity/o/logout/?- HTTP/1.1"),
    ("GET /accounts/%63onfirm-email/MQ:1abc:xyz/ HTTP/1.1", "GET /accounts/confirm-email/-/ HTTP/1.1"),
    ("GET /accounts/password/reset/key%2F5a-d3adb33f/ HTTP/1.1", "GET /accounts/password/reset/key/-/ HTTP/1.1"),
    ("GET /accounts/password/reset/key/5a-d3adb33f%0a/ HTTP/1.1", "GET /accounts/password/reset/key/-/ HTTP/1.1"),
    ("GET /accounts/login/?next=%2Faccounts%2Fconfirm-email%2FMQ%3Akey%2F HTTP/1.1", "GET /accounts/login/?- HTTP/1.1"),
    ("https://pc.example/identity/o/%6cogout?id_token_hint=eyJ", "https://pc.example/identity/o/%6cogout?-"),
    # unchanged
    ("GET /accounts/login/?next=/identity/o/authorize%3Fclient_id%3Dgemp HTTP/1.1",
     "GET /accounts/login/?next=/identity/o/authorize%3Fclient_id%3Dgemp HTTP/1.1"),
    ("GET /identity/o/logout HTTP/1.1", "GET /identity/o/logout HTTP/1.1"),
    ("GET /accounts/confirm-email/ HTTP/1.1", "GET /accounts/confirm-email/ HTTP/1.1"),
])
def test_secret_bearing_paths_are_blanked_however_they_are_spelled(line, logged):
    from argonauth.gunicorn_conf import without_secrets

    assert without_secrets(line) == logged
    assert "eyJ" not in without_secrets(line) and "d3adb33f" not in without_secrets(line)


@pytest.mark.parametrize("raw,path_info,query", [
    ("/identity/o/%6cogout?id_token_hint=eyJ", "/identity/o/logout", "id_token_hint=eyJ"),
    ("//identity/o/logout?id_token_hint=eyJ", "//identity/o/logout", "id_token_hint=eyJ"),
    ("/accounts/login/?next=%2Faccounts%2Fconfirm-email%2FMQ%3Akey%2F", "/accounts/login/", "next=%2Faccounts%2Fconfirm-email%2FMQ%3Akey%2F"),
])
def test_no_atom_of_the_log_line_carries_the_secret(raw, path_info, query):
    import datetime
    from types import SimpleNamespace

    from gunicorn.config import Config

    from argonauth import gunicorn_conf

    request = SimpleNamespace(method="GET", uri=raw, path=raw.split("?")[0], query=query, version=(1, 1), headers=[])
    response = SimpleNamespace(status="200 OK", sent=10, headers=[], response_length=10)
    environ = {"PATH_INFO": path_info, "QUERY_STRING": query, "REQUEST_METHOD": "GET", "RAW_URI": raw, "SERVER_PROTOCOL": "HTTP/1.1"}
    atoms = gunicorn_conf.AccessLogger(Config()).atoms(response, request, environ, datetime.timedelta(seconds=0.1))
    for name in "rUqf":
        assert "eyJ" not in atoms[name] and "MQ" not in atoms[name], (name, atoms[name])


# --- S-19's remainder: every `client` subcommand takes the exact ID ----------------------------

@pytest.mark.parametrize("spelling", ["GEMP", "gemp ", "gémp"])
def test_rotate_secret_needs_the_exact_client_id(spelling):
    import io

    from django.core.management import CommandError, call_command

    gemp = make_client()
    before = Client.objects.get(pk="gemp").secret
    # As MariaDB's collation would: the near spelling finds `gemp`
    with mock.patch.object(Client.objects, "filter", return_value=Client.objects.filter(pk=gemp.pk)), \
         mock.patch.object(Client.objects, "get", return_value=Client.objects.get(pk=gemp.pk)), \
         pytest.raises(CommandError, match="No client"):
        call_command("client", "rotate-secret", spelling, stdout=io.StringIO())
    assert Client.objects.get(pk="gemp").secret == before
    out = io.StringIO()
    call_command("client", "rotate-secret", "gemp", stdout=out)
    assert Client.objects.get(pk="gemp").secret != before and "New client secret" in out.getvalue()


def test_save_refuses_a_near_spelling_of_an_existing_client():
    import io

    from django.core.management import CommandError, call_command

    gemp = make_client()
    with mock.patch.object(Client.objects, "filter", return_value=Client.objects.filter(pk=gemp.pk)), \
         pytest.raises(CommandError, match="already a client"):
        call_command("client", "save", "GEMP", "--name", "X", "--redirect-uri", "https://x.example/cb", stdout=io.StringIO())
    assert Client.objects.get(pk="gemp").name == "Gemp"


# --- R-27's remainder: a symbol with no ink, and stretched spaces ------------------------------

@pytest.mark.parametrize("name", [
    "\U0001D159", "\U0001D159\U0001D159", "Frodo\U0001D159",
    "x" + " " * 38 + "y", "Frodo Baggins", "Frodo Baggins", "Frodo　Baggins", "Frodo Baggins",
    "Frodo  Baggins", "x" + " " * 30 + "y",
])
def test_a_blank_symbol_and_stretched_or_unusual_spaces_are_refused(name):
    from django.core.exceptions import ValidationError

    from accounts.validators import plain_text

    with pytest.raises(ValidationError):
        plain_text(name)


@pytest.mark.parametrize("name", ["Frodo Baggins", "Jean Pierre de la Tour", "李 小龍", "♫ Bard ♫", "x"])
def test_names_with_single_ordinary_spaces_still_pass(name):
    from accounts.validators import plain_text

    plain_text(name)


def test_sign_up_and_the_profile_say_how_to_space_a_name(client):
    from accounts.models import User

    from .helpers import sign_up

    page = sign_up(Browser(), username="merry", email="merry@example.com", display_name="Merry　Brandybuck")
    assert not User.objects.filter(username="merry").exists()
    assert "Put one ordinary space between words." in page.content.decode()
    user = make_user()
    client.force_login(user)
    client.post("/", {"display_name": "\U0001D159", "language": "en"})
    client.post("/", {"display_name": "Frodo  Baggins", "language": "en"})
    user.refresh_from_db()
    assert user.display_name == "Frodo Baggins"
