"""The Link API: mellon-plan 02, "The Link API"."""
import json

import pytest
from django.test import Client as App

from links.models import Link, LinkEvent
from links.services import create_link

from .helpers import basic, make_client, make_user, sign_in_app

pytestmark = pytest.mark.django_db

URL = "/api/v1/links"
BODY = {"external_id": "12345", "external_name": "Frodo", "proof": "password"}


def assert_link(token, body=BODY, client_id="gemp", secret="s3cret", raw=None, **headers):
    if token is not None:
        headers["HTTP_X_ARGONAUTH_USER_TOKEN"] = token
    return App().post(
        URL, data=raw if raw is not None else json.dumps(body), content_type="application/json",
        HTTP_AUTHORIZATION=basic(client_id, secret), **headers,
    )


@pytest.fixture
def frodo():
    make_client()
    user = make_user()
    return user, sign_in_app(user)["access_token"]


def test_creates_a_link_for_the_person_whose_token_it_is(frodo):
    user, token = frodo
    response = assert_link(token)
    assert response.status_code == 201
    body = response.json()
    assert body["system"] == "gemp" and body["id"] == "12345" and body["name"] == "Frodo"
    assert body["proof"] == "password" and body["primary"] is True and body["sub"] == str(user.id)
    link = Link.objects.get()
    assert (link.user, link.system, link.external_id, link.linked_by) == (user, "gemp", "12345", "gemp")


def test_the_same_assertion_again_is_200_and_changes_nothing(frodo):
    _, token = frodo
    assert assert_link(token).status_code == 201
    assert assert_link(token).status_code == 200
    assert Link.objects.count() == 1


def test_an_account_already_linked_to_someone_else_is_409_and_does_not_say_who(frodo):
    _, token = frodo
    sam = make_user("sam", "Samwise")
    assert assert_link(sign_in_app(sam)["access_token"]).status_code == 201
    response = assert_link(token)
    assert response.status_code == 409
    assert "sam" not in response.content.decode().lower()
    assert str(sam.id) not in response.content.decode()
    assert Link.objects.get().user == sam
    assert LinkEvent.objects.filter(outcome="conflict", external_id="12345").exists()


def test_the_system_comes_from_the_client_never_the_request(frodo):
    _, token = frodo
    response = assert_link(token, {**BODY, "system": "wiki"})
    assert response.status_code == 201
    assert Link.objects.get().system == "gemp"


def test_an_app_can_only_assert_links_for_its_own_system():
    make_client("gemp", system="gemp")
    make_client("wiki", system="wiki", visible={"wiki": "all"})
    user = make_user()
    wiki_token = sign_in_app(user, "wiki")["access_token"]
    assert assert_link(wiki_token, client_id="wiki").status_code == 201
    assert list(Link.objects.values_list("system", flat=True)) == ["wiki"]


def test_one_apps_user_token_is_useless_to_another_app():
    make_client("gemp", system="gemp")
    make_client("wiki", system="wiki", visible={"wiki": "all"})
    wiki_token = sign_in_app(make_user(), "wiki")["access_token"]
    assert assert_link(wiki_token, client_id="gemp").status_code == 401
    assert not Link.objects.exists()


@pytest.mark.parametrize("proof", ["email", "admin"])
def test_proofs_not_allowed_for_the_system_are_403(frodo, proof):
    _, token = frodo
    assert assert_link(token, {**BODY, "proof": proof}).status_code == 403
    assert not Link.objects.exists()


@pytest.mark.parametrize("proof", ["password", "session", "created"])
def test_gemp_accepts_its_three_proofs(frodo, proof):
    _, token = frodo
    assert assert_link(token, {**BODY, "proof": proof}).status_code == 201


def test_admin_proof_is_never_accepted_from_an_app_for_any_system():
    for system in ("gemp", "wiki", "forum"):
        make_client(system, system=system, visible={system: "all"})
    user = make_user()
    for system in ("gemp", "wiki", "forum"):
        token = sign_in_app(user, system)["access_token"]
        assert assert_link(token, {**BODY, "proof": "admin"}, client_id=system).status_code == 403


def test_gemp_allows_many_and_the_first_is_primary(frodo):
    _, token = frodo
    for n in range(4):
        assert assert_link(token, {**BODY, "external_id": str(n + 1)}).status_code == 201
    assert list(Link.objects.order_by("linked_at", "pk").values_list("is_primary", flat=True)) == [True, False, False, False]


def test_a_second_wiki_account_is_422():
    make_client("wiki", system="wiki", visible={"wiki": "all"})
    token = sign_in_app(make_user(), "wiki")["access_token"]
    assert assert_link(token, {**BODY, "external_id": "1"}, client_id="wiki").status_code == 201
    assert assert_link(token, {**BODY, "external_id": "2"}, client_id="wiki").status_code == 422
    assert assert_link(token, {**BODY, "external_id": "1"}, client_id="wiki").status_code == 200  # still idempotent
    assert Link.objects.count() == 1


def test_wrong_client_secret_is_401(frodo):
    _, token = frodo
    response = assert_link(token, secret="wrong")
    assert response.status_code == 401
    assert response["WWW-Authenticate"].startswith("Basic")
    assert not Link.objects.exists()


def test_no_client_credentials_is_401(frodo):
    _, token = frodo
    response = App().post(URL, data=json.dumps(BODY), content_type="application/json", HTTP_X_ARGONAUTH_USER_TOKEN=token)
    assert response.status_code == 401


def test_the_client_secret_alone_cannot_bind_an_account_to_someone_who_is_not_present(frodo):
    assert assert_link(None).status_code == 401
    assert assert_link("not-a-token").status_code == 401
    assert not Link.objects.exists()


def test_an_expired_user_token_is_401(frodo):
    from django.utils import timezone

    from allauth.idp.oidc.models import Token

    _, token = frodo
    Token.objects.update(expires_at=timezone.now() - timezone.timedelta(seconds=1))
    assert assert_link(token).status_code == 401


def test_a_disabled_persons_token_is_401(frodo):
    user, token = frodo
    user.is_active = False
    user.save()
    assert assert_link(token).status_code == 401


def test_a_client_with_no_system_cannot_use_the_api():
    make_client("redbook", system="", visible={"tlhh": "all"})
    token = sign_in_app(make_user(), "redbook")["access_token"]
    assert assert_link(token, client_id="redbook").status_code == 403
    assert App().get(f"{URL}/12345", HTTP_AUTHORIZATION=basic("redbook")).status_code == 403


@pytest.mark.parametrize(
    "raw",
    [
        "not json", "[]", "{}", '{"external_id": "1"}',
        '{"external_id": 12345, "external_name": "Frodo", "proof": "password"}',  # id must be text
        '{"external_id": "", "external_name": "Frodo", "proof": "password"}',
        '{"external_id": "1", "external_name": "Frodo", "proof": "vibes"}',
        json.dumps({"external_id": "x" * 65, "external_name": "Frodo", "proof": "password"}),
        json.dumps({"external_id": "1", "external_name": "x" * 5000, "proof": "password"}),
    ],
)
def test_malformed_bodies_are_400(frodo, raw):
    _, token = frodo
    assert assert_link(token, raw=raw).status_code == 400
    assert not Link.objects.exists()


def test_get_is_not_an_assertion(frodo):
    """GET at the same address asks for an account's links, and needs to say whose."""
    response = App().get(URL, HTTP_AUTHORIZATION=basic())
    assert response.status_code == 400 and response.json()["error"] == "bad_request"
    for method in ("put", "delete", "patch"):
        assert getattr(App(), method)(URL, HTTP_AUTHORIZATION=basic()).status_code == 405
    assert not Link.objects.exists()


def test_lookup_says_whether_and_to_whom_an_account_is_linked(frodo):
    user, token = frodo
    assert App().get(f"{URL}/12345", HTTP_AUTHORIZATION=basic()).json() == {
        "linked": False, "system": "gemp", "id": "12345",
    }
    assert_link(token)
    body = App().get(f"{URL}/12345", HTTP_AUTHORIZATION=basic()).json()
    assert body["linked"] is True and body["sub"] == str(user.id) and body["name"] == "Frodo"


def test_lookup_needs_the_client_secret_and_sees_only_its_own_system(frodo):
    user, _ = frodo
    create_link(user=user, system="tlhh", external_id="881", external_name="frodo_b", proof="email", linked_by="test")
    assert App().get(f"{URL}/881").status_code == 401
    assert App().get(f"{URL}/881", HTTP_AUTHORIZATION=basic(secret="wrong")).status_code == 401
    assert App().get(f"{URL}/881", HTTP_AUTHORIZATION=basic()).json()["linked"] is False  # that is a TLHH id


def test_every_call_is_logged(frodo):
    _, token = frodo
    assert_link(token)
    assert_link(token)
    assert_link(token, {**BODY, "proof": "email"})
    assert_link("bogus")
    assert_link(token, secret="wrong")
    App().get(f"{URL}/12345", HTTP_AUTHORIZATION=basic())
    outcomes = list(LinkEvent.objects.order_by("at", "pk").values_list("action", "outcome"))
    assert outcomes == [
        ("assert", "created"), ("assert", "exists"), ("assert", "proof_refused"),
        ("assert", "invalid_user_token"), ("auth", "invalid_client"), ("lookup", "linked"),
    ]


def test_assertions_are_rate_limited_per_person(frodo, settings):
    _, token = frodo
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "per_user": (3, 3600)}
    statuses = [assert_link(token, {**BODY, "external_id": str(n + 1)}).status_code for n in range(5)]
    assert statuses == [201, 201, 201, 429, 429]


def test_calls_are_rate_limited_per_client(frodo, settings):
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "per_client": (2, 60)}
    statuses = [App().get(f"{URL}/1", HTTP_AUTHORIZATION=basic()).status_code for _ in range(4)]
    assert statuses == [200, 200, 429, 429]


def test_secret_guessing_is_rate_limited_per_address(frodo, settings):
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "auth_per_ip": (2, 60)}
    statuses = [App().get(f"{URL}/1", HTTP_AUTHORIZATION=basic(secret="guess")).status_code for _ in range(4)]
    assert statuses == [401, 401, 429, 429]


# --- An account's links, asked by sub (mellon-plan 12) ---------------------------

def by_sub(sub, client_id="gemp", secret="s3cret"):
    return App().get(URL, {"sub": str(sub)}, HTTP_AUTHORIZATION=basic(client_id, secret))


def _link(user, system, external_id, name, proof="password"):
    return create_link(user=user, system=system, external_id=external_id, external_name=name, proof=proof, linked_by="test").link


def test_an_app_can_ask_which_of_its_accounts_a_pc_account_has(frodo):
    """What an app told "this account's links changed" needs: the links as they are now,
    without waiting for the person to sign in."""
    user, _ = frodo
    first, second = _link(user, "gemp", "12345", "Frodo"), _link(user, "gemp", "777", "Underhill", "session")
    _link(user, "wiki", "9", "Frodo")  # not Gemp's to see
    _link(make_user("sam", "Samwise"), "gemp", "555", "Sam")  # not this account's
    response = by_sub(user.pk)
    assert response.status_code == 200
    assert response.json() == {
        "sub": str(user.pk), "active": True,
        "links": [
            {"system": "gemp", "id": "12345", "name": "Frodo", "proof": "password", "primary": True, "linked_at": first.linked_at.isoformat()},
            {"system": "gemp", "id": "777", "name": "Underhill", "proof": "session", "primary": False, "linked_at": second.linked_at.isoformat()},
        ],
    }
    event = LinkEvent.objects.first()
    assert (event.action, event.outcome, event.actor, event.user) == ("lookup", "account", "gemp", user)


def test_the_answer_is_what_userinfo_would_say_for_that_client(frodo):
    """One rule for what an app is shown, whichever way it asks."""
    from oidc.adapter import ArgonauthOIDCAdapter

    user, _ = frodo
    redbook = make_client("redbook", system="", visible={"tlhh": "all", "cc": "all", "gemp": "primary"})
    _link(user, "gemp", "12345", "Frodo")
    _link(user, "gemp", "777", "Underhill")  # not primary: Red Book is not shown it
    create_link(user=user, system="tlhh", external_id="42", external_name="FrodoOfTheShire", proof="email", linked_by="admin", by_admin=True)
    for client_id, client in (("redbook", redbook), ("gemp", make_client())):
        told = by_sub(user.pk, client_id).json()["links"]
        userinfo = ArgonauthOIDCAdapter().get_claims("userinfo", user, client, ("openid", "links"))["links"]
        assert userinfo and len(told) == len(userinfo)
        for mine, theirs in zip(told, userinfo):
            assert {**theirs, "primary": theirs.get("primary", False)} == {k: v for k, v in mine.items() if k != "linked_at"}
    assert [(link["system"], link["id"]) for link in by_sub(user.pk, "redbook").json()["links"]] == [("gemp", "12345"), ("tlhh", "42")]


def test_a_client_that_speaks_for_no_system_is_answered_but_still_cannot_assert_or_look_up_by_id(frodo):
    user, _ = frodo
    make_client("redbook", system="", visible={"tlhh": "all"})
    assert by_sub(user.pk, "redbook").json() == {"sub": str(user.pk), "active": True, "links": []}
    assert App().get(f"{URL}/12345", HTTP_AUTHORIZATION=basic("redbook")).status_code == 403
    # ...and one that may see nothing is told nothing
    make_client("blind", system="", visible={})
    _link(user, "gemp", "12345", "Frodo")
    assert by_sub(user.pk, "blind").json()["links"] == []


def test_an_account_that_is_off_erased_or_unknown_is_not_active(frodo):
    import uuid

    from accounts import erasure

    user, _ = frodo
    _link(user, "gemp", "12345", "Frodo")
    user.is_active = False
    user.save()
    answer = by_sub(user.pk).json()
    assert answer["active"] is False and [link["id"] for link in answer["links"]] == ["12345"]
    erasure.erase(user)  # the shell keeps its links, so nobody else can claim them
    answer = by_sub(user.pk).json()
    assert answer["active"] is False and [link["id"] for link in answer["links"]] == ["12345"]
    nobody = uuid.uuid4()
    assert by_sub(nobody).json() == {"sub": str(nobody), "active": False, "links": []}
    assert LinkEvent.objects.first().outcome == "no_account"


@pytest.mark.parametrize("sub", ["", "frodo", "12345", "760f5b53", "' OR 1=1 --", "x" * 5000])
def test_something_that_is_not_a_sub_is_a_bad_request(frodo, sub):
    response = by_sub(sub)
    assert response.status_code == 400 and response.json()["error"] == "bad_request"


def test_asking_by_sub_needs_the_apps_secret_and_counts_against_its_calls(frodo, settings):
    user, _ = frodo
    assert by_sub(user.pk, secret="wrong").status_code == 401
    assert App().get(URL, {"sub": str(user.pk)}).status_code == 401
    settings.LINK_API_RATE_LIMITS = {**settings.LINK_API_RATE_LIMITS, "per_client": (2, 60)}
    assert [by_sub(user.pk).status_code for _ in range(3)] == [200, 200, 429]
    assert App().get(f"{URL}/12345", HTTP_AUTHORIZATION=basic()).status_code == 429  # one count for all look-ups
