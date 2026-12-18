"""The re-check of 2026-11-24, for the sign-in provider and what apps are told: auth_time,
prompt and max_age (S-05), the limits toward the apps' servers (S-10, S-16, S-19), refused
authorization parameters (A-08), the sign-out page (S-11), and display names (R-27)."""
import base64
import json
import re
import time
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import mail
from django.test import Client as Browser

from allauth.idp.oidc.models import Client

from .helpers import (
    PASSWORD, asked_whose_sign_in, authorize, basic, code_from, make_client, make_user, proceed, redeem, sign_up,
    verification_link,
)

pytestmark = pytest.mark.django_db
DAYS = 86400
NEW_PASSWORD = PASSWORD  # sign_up uses the same password


def claims(tokens):
    part = tokens["id_token"].split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def id_token_for(browser, **ask):
    response, verifier = authorize(browser, **ask)
    if asked_whose_sign_in(response):  # not the first trip to an app since this browser signed in
        response = proceed(browser, response)
    return claims(redeem(Browser(), code_from(response), verifier).json())


def registering_from_the_app():
    """A browser sent here by GEMP, registering. Returns (browser, GEMP's request)."""
    make_client()
    browser = Browser()
    to_sign_in, _ = authorize(browser)
    request = parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]
    assert sign_up(browser, username="pippin", email="pippin@example.com", next=request)["Location"] == "/accounts/confirm-email/"
    return browser, request


def signed_in_by_confirm():
    browser, _ = registering_from_the_app()
    assert browser.post(verification_link()).status_code == 302
    assert "_auth_user_id" in browser.session
    return browser


def signed_in_by_code():
    browser, request = registering_from_the_app()
    code = re.search(r"^\s{4}(\d{6})$", mail.outbox[-1].body, re.M).group(1)
    assert browser.post("/accounts/confirm-email/code/", {"code": code})["Location"] == request
    assert "_auth_user_id" in browser.session
    return browser


def sign_in_elsewhere(username="pippin"):
    assert Browser().post("/accounts/login/", {"login": username, "password": PASSWORD}).status_code == 302


def age_the_session(browser, days):
    """Move every record of when this session signed in back by `days`."""
    session = browser.session
    for record in session.get("account_authentication_methods") or []:
        record["at"] -= days * DAYS
    if "argonauth_signed_in_at" in session:
        session["argonauth_signed_in_at"] = {**session["argonauth_signed_in_at"], "at": session["argonauth_signed_in_at"]["at"] - days * DAYS}
    session.save()


def is_asked(browser, response):
    """Did this answer lead to a password page rather than a code? Follows this server's own hops."""
    for _ in range(4):
        location = response.get("Location", "")
        if "code=" in location:
            return False
        if "/accounts/reauthenticate/" in location or "/accounts/login/" in location:
            return True
        if not location.startswith("/identity/o/authorize"):
            return False
        response = browser.get(location)
    return False


# --- S-05: auth_time is this session's own sign-in, or absent ---------------------------------

@pytest.mark.parametrize("how", [signed_in_by_confirm, signed_in_by_code], ids=["confirm", "code"])
def test_a_session_begun_by_confirming_says_when_it_began_and_a_later_sign_in_elsewhere_does_not_move_it(how):
    browser = how()
    first = id_token_for(browser)["auth_time"]
    assert abs(first - time.time()) < 60
    time.sleep(1.1)
    sign_in_elsewhere()
    assert id_token_for(browser)["auth_time"] == first


@pytest.mark.parametrize("how", [signed_in_by_confirm, signed_in_by_code], ids=["confirm", "code"])
def test_max_age_on_an_old_confirmed_session_asks_even_after_a_sign_in_on_another_device(how):
    browser = how()
    age_the_session(browser, 20)
    sign_in_elsewhere()
    response, _ = authorize(browser, max_age="300")
    assert is_asked(browser, response)


def test_a_session_that_cannot_say_when_it_signed_in_has_no_auth_time_and_is_always_asked():
    make_client()
    make_user()
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).status_code == 302
    session = browser.session
    for key in ("account_authentication_methods", "argonauth_signed_in_at"):
        session.pop(key, None)
    session.save()
    sign_in_elsewhere("frodo")  # moves the account's last sign-in to now: never borrowed
    assert "auth_time" not in id_token_for(browser)
    for ask in ({"max_age": str(30 * DAYS)}, {"prompt": "login"}):
        response, _ = authorize(browser, **ask)
        assert is_asked(browser, response), ask
    response, _ = authorize(browser, prompt="none", max_age=str(30 * DAYS))
    assert parse_qs(urlsplit(response["Location"]).query)["error"] == ["login_required"]


def test_the_id_token_says_when_whichever_way_the_browser_asks_for_the_code():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser, response_mode="fragment")
    code = parse_qs(urlsplit(response["Location"]).fragment)["code"][0]
    assert abs(claims(redeem(Browser(), code, verifier).json())["auth_time"] - time.time()) < 60


# --- S-05: the "asked at" mark for prompt=login is this browser's, this request's, and used once --

def old_session():
    make_client()
    make_user()
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).status_code == 302
    age_the_session(browser, 20)
    return browser


def mark_of(response):
    return parse_qs(urlsplit(response["Location"]).query)["argonauth_asked_at"][0]


def test_a_mark_from_another_browser_starts_the_asking_over():
    browser = old_session()
    elsewhere = mark_of(authorize(Browser(), prompt="login")[0])
    time.sleep(1.1)
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})  # a sign-in after it was made
    age_the_session(browser, 0)
    response, _ = authorize(browser, prompt="login", argonauth_asked_at=elsewhere)
    assert "code=" not in response["Location"] and mark_of(response) != elsewhere


def test_a_mark_works_once_and_only_for_the_request_it_was_made_for():
    browser = old_session()
    response, verifier = authorize(browser, prompt="login")
    stamped = response["Location"]
    page = browser.get(stamped)["Location"]
    assert page.startswith("/accounts/reauthenticate/")
    assert browser.post(page, {"password": PASSWORD})["Location"] == stamped
    # The same mark on a different request (another app's address, another scope) is not honoured
    moved = stamped.replace("scope=openid+profile+email+links", "scope=openid")
    assert moved != stamped and "code=" not in browser.get(moved)["Location"]
    done = browser.get(stamped)
    assert "code=" in done["Location"]
    # Used: opening it again asks again
    assert "code=" not in browser.get(stamped)["Location"]


def test_prompt_none_together_with_another_value_is_an_error_for_the_app():
    browser = old_session()
    response, _ = authorize(browser, prompt="none login")
    answer = parse_qs(urlsplit(response["Location"]).query)
    assert response["Location"].startswith("https://app.example/callback?")
    assert answer["error"] == ["invalid_request"] and answer["state"] == ["st4te"] and "code" not in answer


# --- A-08: parameters this server does not offer --------------------------------------------------

@pytest.mark.parametrize("name,error", [
    ("request", "request_not_supported"), ("request_uri", "request_uri_not_supported"), ("resource", "invalid_target"),
])
def test_request_objects_and_resource_indicators_are_refused_to_the_app(name, error):
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, _ = authorize(browser, **{name: "https://elsewhere.example/x"})
    answer = parse_qs(urlsplit(response["Location"]).query)
    assert answer["error"] == [error] and answer["state"] == ["st4te"] and "code" not in answer


def test_a_resource_at_the_token_endpoint_is_refused():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser)
    answer = redeem(Browser(), code_from(response), verifier, resource="https://elsewhere.example/")
    assert answer.status_code == 400 and answer.json()["error"] == "invalid_target"


# --- S-10, S-16: the token endpoint and wrong secrets ---------------------------------------------

TOKEN_FORM = {"grant_type": "authorization_code", "code": "x", "redirect_uri": "https://app.example/callback", "code_verifier": "x" * 43}


def token(ip="203.0.113.9", client_id="gemp", secret="s3cret"):
    return Browser(REMOTE_ADDR=ip).post("/identity/o/api/token", TOKEN_FORM, HTTP_AUTHORIZATION=basic(client_id, secret))


def hashes():
    return mock.patch.object(Client, "check_secret", autospec=True, side_effect=Client.check_secret)


def test_one_apps_stale_secret_does_not_cut_off_another_app_on_the_same_server(settings):
    settings.CLIENT_SECRET_CHECKS = {**settings.CLIENT_SECRET_CHECKS, "per_address": (5, 60)}
    make_client("gemp")
    make_client("redbook", system="", visible={}, secret="rb-secret")
    statuses = [token(client_id="redbook", secret="stale").status_code for _ in range(7)]
    assert statuses == [401] * 5 + [429] * 2
    assert token().status_code == 400  # GEMP's right secret, never used before: checked, and only the code is bad


def test_a_right_secret_is_let_through_even_once_its_own_address_has_used_up_the_wrong_ones(settings):
    settings.CLIENT_SECRET_CHECKS = {**settings.CLIENT_SECRET_CHECKS, "per_address": (3, 60)}
    make_client()
    assert token().status_code == 400  # GEMP redeems codes all the time: its secret is known right
    # (a right secret uses up none of the three, and is not checked or counted again; Q-02)
    assert [token(secret="guess").status_code for _ in range(4)] == [401, 401, 401, 429]
    assert token().status_code == 400


def test_a_refusal_says_when_to_come_back_in_plain_oauth_terms(settings):
    settings.CLIENT_SECRET_CHECKS = {**settings.CLIENT_SECRET_CHECKS, "per_address": (1, 60)}
    make_client()
    token(secret="guess")
    refused = token(secret="guess")
    # The time actually left, and RFC 6749 5.2's least-wrong code for "not now" (Q-02, N3-T4-07)
    assert refused.status_code == 429 and 59 <= int(refused["Retry-After"]) <= 60
    assert refused.json()["error"] == "invalid_request"


def test_a_burst_of_wrong_secrets_never_runs_more_hashes_than_the_limit(settings):
    settings.CLIENT_SECRET_CHECKS = {"per_address": (10, 60), "per_client": (25, 60)}
    make_client()
    with hashes() as hashed:
        from_one = [token(secret="guess").status_code for _ in range(15)]
    assert hashed.call_count == 10 and from_one.count(429) == 5
    # ...and addresses that have been wrong are together held to the per-client limit. An
    # address new to this app is never held to what others did (Q-02: it may be the app's own
    # server after a rotation), so each gets its first check: the limit, plus one per address.
    # Here the first three addresses fill the 15 left; the other seven get one each.
    with hashes() as hashed:
        spread = [token(ip=f"2001:db8:{n:x}::1", secret="guess").status_code for n in range(10) for _ in range(5)]
    assert hashed.call_count == 15 + 7 and spread.count(401) == 22


def test_a_right_secret_is_hashed_once_and_then_remembered_until_the_secret_changes():
    from oidc.clients import rotate_secret

    make_client()
    with hashes() as hashed:
        assert [token().status_code for _ in range(5)] == [400] * 5
    assert hashed.call_count == 1
    new = rotate_secret("gemp")
    assert token().status_code == 401
    assert token(secret=new).status_code == 400


def test_a_real_sign_in_still_works_end_to_end_and_the_secret_in_the_body_too():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser)
    data = {"grant_type": "authorization_code", "code": code_from(response), "redirect_uri": "https://app.example/callback",
            "code_verifier": verifier, "client_id": "gemp", "client_secret": "s3cret"}
    answer = Browser().post("/identity/o/api/token", data)
    assert answer.status_code == 200 and "id_token" in answer.json()


# --- S-19: client IDs are matched exactly ----------------------------------------------------------

@pytest.mark.parametrize("spelling", ["GEMP", "gemp ", "gémp", "Gémp"])
def test_a_client_id_is_only_ever_its_own_exact_spelling(spelling):
    """On MariaDB the database would match these to `gemp`; the ID is compared again after fetching."""
    from oidc import clients

    gemp = make_client()
    with mock.patch.object(Client.objects, "filter", return_value=Client.objects.filter(pk=gemp.pk)):
        assert clients.lookup(spelling) is None
    assert clients.lookup("gemp") == gemp
    assert token(client_id=spelling).status_code == 401
    assert Browser().get("/api/v1/links/1", HTTP_AUTHORIZATION=basic(spelling)).status_code == 401
    response, _ = authorize(Browser(), client_id=spelling)
    assert response.status_code == 400


# --- S-10: the Link API ------------------------------------------------------------------------------

def test_the_link_api_says_when_to_come_back(settings):
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "per_client": (1, 60)}
    make_client()
    Browser().get("/api/v1/links/1", HTTP_AUTHORIZATION=basic())
    refused = Browser().get("/api/v1/links/1", HTTP_AUTHORIZATION=basic())
    assert refused.status_code == 429 and refused["Retry-After"] == "60"


def test_gemps_documented_pattern_gets_through_with_the_defaults(settings):
    """300 look-ups a minute, and a few hundred at once when GEMP checks profiles."""
    assert settings.LINK_API_RATE_LIMITS["per_client"][0] >= 300 + 400
    make_client()
    with hashes() as hashed:
        assert {Browser().get(f"/api/v1/links/{n + 1}", HTTP_AUTHORIZATION=basic()).status_code for n in range(50)} == {200}
    assert hashed.call_count == 1


@pytest.mark.parametrize("name,value,setting,expected", [
    ("ARGONAUTH_SECRET_CHECKS_PER_ADDRESS", "7", "s.CLIENT_SECRET_CHECKS['per_address']", "(7, 60)"),
    ("ARGONAUTH_SECRET_CHECKS_PER_CLIENT", "70", "s.CLIENT_SECRET_CHECKS['per_client']", "(70, 60)"),
    ("ARGONAUTH_LINK_API_CALLS_PER_CLIENT", "900", "s.LINK_API_RATE_LIMITS['per_client']", "(900, 60)"),
    ("ARGONAUTH_LINK_API_FAILURES_PER_ADDRESS", "9", "s.LINK_API_RATE_LIMITS['auth_per_ip']", "(9, 60)"),
])
def test_the_limits_are_settings(name, value, setting, expected):
    from .test_settings import PROD, load

    out = load({**PROD, name: value}, f"import django; from django.conf import settings as s; django.setup(); print({setting})")
    assert out.stdout.strip() == expected, out.stderr
    assert load({**PROD, name: "0"}).returncode != 0


def test_every_limit_setting_is_passed_by_docker_and_explained_in_both_examples():
    from pathlib import Path

    docker = Path(__file__).resolve().parent.parent / "docker"
    names = ["ARGONAUTH_SECRET_CHECKS_PER_ADDRESS", "ARGONAUTH_SECRET_CHECKS_PER_CLIENT",
             "ARGONAUTH_LINK_API_CALLS_PER_CLIENT", "ARGONAUTH_LINK_API_FAILURES_PER_ADDRESS"]
    nginx = ["ARGONAUTH_NGINX_TOKEN_RATE", "ARGONAUTH_NGINX_TOKEN_BURST", "ARGONAUTH_NGINX_LINK_API_RATE", "ARGONAUTH_NGINX_LINK_API_BURST"]
    compose = (docker / "docker-compose.yml").read_text()
    for name in names:
        assert re.search(rf"^\s+{name}:", compose, re.M), name
    for example in (".env.prod.example", ".env.local.example"):
        text = (docker / example).read_text()
        # The web server in front is a server's: a dev machine has none to set limits for
        for name in names + (nginx if example == ".env.prod.example" else []):
            assert re.search(rf"^#?\s*{name}=", text, re.M), (example, name)


# --- nginx: the token endpoint has a zone of its own, and the numbers come from docker/.env ---------

def render_nginx(tmp_path, extra=""):
    import shutil
    import subprocess
    from pathlib import Path

    repo = Path(__file__).resolve().parent.parent
    root = tmp_path / "argonauth"
    shutil.copytree(repo / "deploy", root / "deploy")
    (root / "docker").mkdir()
    (root / "docker" / ".env").write_text("ARGONAUTH_SITE_URL=https://auth.example.org\nARGONAUTH_PORT=8000\n"
                                          "ARGONAUTH_NGINX_SSL_SNIPPET=snippets/ssl-example.conf\n" + extra)
    return subprocess.run(["sh", str(root / "deploy" / "nginx-conf.sh")], capture_output=True, text=True)


def test_sign_ins_and_look_ups_are_limited_in_separate_zones(tmp_path):
    conf = render_nginx(tmp_path).stdout
    token_zone = re.search(r"location ~ \^/identity/o/api/ \{(.*?)\}", conf, re.S).group(1)
    links_zone = re.search(r"location \^~ /api/v1/ \{(.*?)\}", conf, re.S).group(1)
    assert "zone=argonauth_token " in token_zone and "zone=argonauth_link_api " in links_zone
    assert re.search(r"zone=argonauth_link_api:10m rate=(\d+)r/s", conf).group(1)
    burst = int(re.search(r"zone=argonauth_link_api burst=(\d+)", links_zone).group(1))
    assert burst >= 300  # a few hundred look-ups at once


def test_the_nginx_numbers_come_from_the_env_file_and_nonsense_is_refused(tmp_path):
    done = render_nginx(tmp_path, "ARGONAUTH_NGINX_LINK_API_RATE=33\nARGONAUTH_NGINX_LINK_API_BURST=777\n"
                                  "ARGONAUTH_NGINX_TOKEN_RATE=4\nARGONAUTH_NGINX_TOKEN_BURST=12\n")
    assert done.returncode == 0, done.stderr
    assert "zone=argonauth_link_api:10m rate=33r/s" in done.stdout and "zone=argonauth_link_api burst=777 " in done.stdout
    assert "zone=argonauth_token:10m rate=4r/s" in done.stdout and "zone=argonauth_token burst=12 " in done.stdout
    assert render_nginx(tmp_path / "x", "ARGONAUTH_NGINX_TOKEN_BURST=lots\n").returncode != 0


# --- R-21: the sign-out address carries a whole ID token: kept out of the logs ----------------------

def test_the_sign_out_address_is_logged_without_its_query_string(tmp_path):
    from argonauth import gunicorn_conf

    blank = gunicorn_conf.without_secrets
    assert blank("GET /identity/o/logout?id_token_hint=eyJ.x.y&post_logout_redirect_uri=https://a/ HTTP/1.1") == \
        "GET /identity/o/logout?- HTTP/1.1"
    assert blank("GET /identity/o/logout HTTP/1.1") == "GET /identity/o/logout HTTP/1.1"
    conf = render_nginx(tmp_path).stdout
    logout = re.search(r"location (?:= |~\*? \^)/identity/o/logout \{(.*?)\}", conf, re.S).group(1)
    assert "argonauth_no_query" in logout and "limit_req zone=" in logout


# --- S-11: the sign-out page claims an app signed someone out only when it did --------------------

def test_a_sign_out_link_with_only_a_client_id_does_not_say_the_app_signed_you_out():
    make_client()
    browser = Browser()
    browser.force_login(make_user())
    page = browser.get("/identity/o/logout", {"client_id": "gemp"}).content.decode()
    assert "has signed you out" not in page and "Sign out of your Player" in page
    # A hint that is not an ID token from here proves nothing either
    page = browser.get("/identity/o/logout", {"client_id": "gemp", "id_token_hint": "eyJhbGciOiJub25lIn0.eyJhdWQiOiJnZW1wIn0."}).content.decode()
    assert "has signed you out" not in page


def test_sign_out_with_the_persons_own_id_token_still_signs_out_at_once():
    """Decision 5: unchanged."""
    from oidc.clients import save_client

    save_client(client_id="gemp", name="GEMP", redirect_uris=["https://app.example/callback"], post_logout_uris=["https://app.example/out"], secret="s3cret")
    browser = Browser()
    browser.force_login(make_user())
    response, verifier = authorize(browser, scope="openid profile")
    hint = redeem(Browser(), code_from(response), verifier).json()["id_token"]
    done = browser.get("/identity/o/logout", {"id_token_hint": hint, "post_logout_redirect_uri": "https://app.example/out"})
    assert done["Location"] == "https://app.example/out" and "_auth_user_id" not in browser.session


# --- R-27: display names that cannot be seen ---------------------------------------------------------

@pytest.mark.parametrize("name", [
    "ㅤ", "ㅤAdminㅤ", "ﾠﾠ", "⠀", "Gan͏dalf", "ᅟᅠ", "x᠋",
    "Z" + "̶" * 4, " ́́ ",
])
def test_names_that_cannot_be_seen_are_refused(name):
    from django.core.exceptions import ValidationError

    from accounts.validators import plain_text

    with pytest.raises(ValidationError):
        plain_text(name)


@pytest.mark.parametrize("name", [
    "Frodo Baggins", "Nguyễn Thị Ánh", "Nguyễn", "ฟรอโด้", "Éowyn", "Gríma", "Ōkami", "李小龍", "Тинувиэль",
    "Z̶̶̶", "Smeagol!", "42",
])
def test_ordinary_names_in_any_script_still_pass(name):
    from accounts.validators import plain_text

    plain_text(name)


def test_sign_up_and_the_profile_refuse_a_blank_looking_name(client):
    from accounts.models import User

    sign_up(Browser(), username="merry", email="merry@example.com", display_name="\u3164\u3164")
    assert not User.objects.filter(username="merry").exists()
    user = make_user()
    client.force_login(user)
    client.post("/", {"display_name": "\u2800\u2800", "language": "en"})
    user.refresh_from_db()
    assert user.display_name == "Frodo Baggins"
