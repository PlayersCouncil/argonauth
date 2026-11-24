"""The 2026-11-23 audit: what is accepted from people and from apps (R-19, R-20, R-27, R-34)."""
import json

import pytest
from django.core import mail
from django.test import Client as Browser

from accounts.models import User
from links.models import Link
from links.systems import SYSTEMS

from .helpers import basic, make_client, make_user, sign_in_app, sign_up

pytestmark = pytest.mark.django_db
LINKS = "/api/v1/links"


# --- R-20: one account, one spelling ---------------------------------------------------------

@pytest.fixture
def two_people():
    make_client()
    return sign_in_app(make_user())["access_token"], sign_in_app(make_user("sam", "Samwise"))["access_token"]


def assert_link(token, external_id):
    body = json.dumps({"external_id": external_id, "external_name": "Frodo", "proof": "password"})
    return Browser().post(LINKS, body, content_type="application/json", HTTP_AUTHORIZATION=basic(), HTTP_X_ARGONAUTH_USER_TOKEN=token)


@pytest.mark.parametrize("spelling", ["012345", " 12345", "12345 ", "12345\t", "+12345", "12345.0", "1e4", "١٢٣", "0", "-5", "12345" * 5])
def test_a_gemp_player_id_is_accepted_in_one_spelling_only(two_people, spelling):
    frodo, sam = two_people
    assert assert_link(frodo, "12345").status_code == 201
    refused = assert_link(sam, spelling)
    assert refused.status_code == 400 and "plain form" in refused.json()["message"]
    assert Link.objects.count() == 1
    # Looking one up is held to the same form (the URL is quoted, as a client library would)
    from urllib.parse import quote

    assert Browser().get(f"{LINKS}/{quote(spelling, safe='')}", HTTP_AUTHORIZATION=basic()).status_code == 400


def test_every_system_has_a_form_for_its_ids_and_the_seeded_ones_fit():
    from links.management.commands.seed_dev import PEOPLE

    assert SYSTEMS["gemp"].is_an_id("900001") and not SYSTEMS["gemp"].is_an_id("abc")
    assert SYSTEMS["tlhh"].is_an_id("member-12.x") and not SYSTEMS["tlhh"].is_an_id("Member 12")
    for _, _, _, links in PEOPLE:
        for system, external_id, _, _ in links:
            assert SYSTEMS[system].is_an_id(external_id), (system, external_id)


def test_the_admins_link_form_holds_to_the_same_rule():
    from .test_hardening import staff_browser

    frodo = make_user()
    browser = staff_browser()
    form = {"user": str(frodo.pk), "system": "gemp", "external_id": "0123", "external_name": "Frodo", "reason": "Checked on Discord"}
    page = browser.post("/admin/links/link/add/", form)
    assert page.status_code == 200 and "plain form" in page.content.decode() and not Link.objects.exists()
    assert browser.post("/admin/links/link/add/", {**form, "external_id": "123"}).status_code == 302


# --- R-27: names that can be shown ----------------------------------------------------------------

BAD_NAMES = ["Frodo\nBaggins", "‮osdnaG", "Sam\x07", "Gan​dalf", "⁦Admin⁩", "Bil bo"]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_a_display_name_with_invisible_or_reordering_characters_is_refused_everywhere(client, name):
    sign_up(client, display_name=name)
    assert not User.objects.exists()
    user = make_user()
    client.force_login(user)
    client.post("/", {"display_name": name, "language": "en"})
    user.refresh_from_db()
    assert user.display_name == "Frodo Baggins"


@pytest.mark.parametrize("name", ["Frodo Baggins", "Éowyn", "Þórr the 2nd", "ゴラム", "O'Neil-Smith (EU)", "🧙 Gandalf"])
def test_ordinary_names_in_any_script_are_fine(client, name):
    sign_up(client, display_name=name)
    assert User.objects.get().display_name == name


def test_security_emails_print_a_browsers_name_as_one_plain_line():
    from django.test import RequestFactory

    from accounts.adapter import AccountAdapter

    request = RequestFactory().get("/", HTTP_USER_AGENT="Mozilla\r\nBcc: x@evil.example ‮" + "A" * 500)
    said = AccountAdapter(request).get_http_user_agent(request)
    assert "\n" not in said and "\r" not in said and "‮" not in said and len(said) == 200


# --- R-19: mail a stranger can cause -----------------------------------------------------------------

def test_one_address_can_cause_only_so_much_mail_in_a_day(settings):
    settings.MAIL_CAUSED_PER_ADDRESS = (3, 86400)
    settings.ACCOUNT_RATE_LIMITS = {**settings.ACCOUNT_RATE_LIMITS, "signup": "1000/m/ip", "reset_password": "1000/m/ip"}
    for n in range(5):
        sign_up(Browser(REMOTE_ADDR="203.0.113.7"), username=f"user{n}", email=f"victim{n}@example.org")
    assert len(mail.outbox) == 3
    # Someone else, somewhere else, is unaffected
    sign_up(Browser(REMOTE_ADDR="203.0.113.8"), username="honest", email="honest@example.org")
    assert len(mail.outbox) == 4


def test_no_such_account_mail_goes_to_one_address_twice_a_day_at_most(settings):
    settings.ACCOUNT_RATE_LIMITS = {**settings.ACCOUNT_RATE_LIMITS, "reset_password": "1000/m/ip"}
    for n in range(6):
        Browser(REMOTE_ADDR=f"203.0.113.{n}").post("/accounts/password/reset/", {"email": "stranger@example.org"})
    assert len(mail.outbox) == 2
    # A member's own reset is not rationed this way
    make_user()
    for n in range(6):
        Browser(REMOTE_ADDR=f"203.0.114.{n}").post("/accounts/password/reset/", {"email": "frodo@example.com"})
    assert len(mail.outbox) == 8


# --- R-34 ----------------------------------------------------------------------------------------------

def test_a_second_username_request_while_one_is_open_opens_nothing():
    from accounts import username_requests
    from modqueue.models import Item

    frodo = make_user()
    assert username_requests.request_change(frodo, "underhill", "Travelling") is not None
    assert username_requests.request_change(frodo, "baggins", "Changed my mind") is None
    assert Item.objects.count() == 1
