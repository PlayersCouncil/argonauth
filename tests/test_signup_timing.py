"""Sign-up forms sent back faster than a person could fill them (mellon-plan 01, "Bots";
the audit of 2026-11-23, X-01 and R-39). The form is shown again with a sentence; only
the hidden honeypot field is answered with a pretended success."""
import re
import time
from unittest import mock

import pytest
from django.core import mail, signing
from django.test import Client as Browser

from accounts.models import User

from .helpers import PASSWORD, make_user

pytestmark = pytest.mark.django_db

DATA = {
    "username": "Frodo", "email": "frodo@example.com", "display_name": "Frodo", "password1": PASSWORD,
    "password2": PASSWORD,
}
QUICK = "That was quick! Please check your details and press Register again."
OPEN_A_WHILE = "This page had been open for a while."


@pytest.fixture(autouse=True)
def timing_on(settings):
    settings.SIGNUP_MIN_SECONDS = 2


def stamp_in(html):
    return re.search(r'name="rendered" value="([^"]+)"', html).group(1)


def stamp_from(client):
    return stamp_in(client.get("/accounts/signup/").content.decode())


def later(seconds):
    return mock.patch("time.time", return_value=time.time() + seconds)


def shown_again(response, sentence):
    page = response.content.decode()
    assert response.status_code == 200 and sentence in page
    assert not User.objects.exists() and not mail.outbox
    assert 'value="Frodo"' in page and 'value="frodo@example.com"' in page  # nothing to type again but the password
    return stamp_in(page)


def test_a_form_sent_at_once_comes_back_saying_so_and_pressing_register_again_is_enough(client):
    stamp = shown_again(client.post("/accounts/signup/", {**DATA, "rendered": stamp_from(client)}), QUICK)
    with later(3):
        assert client.post("/accounts/signup/", {**DATA, "rendered": stamp}).status_code == 302
    assert User.objects.filter(username="Frodo").exists() and len(mail.outbox) == 1


def test_a_form_left_open_too_long_comes_back_with_a_fresh_note(client, settings):
    old = stamp_from(client)
    with later(settings.SIGNUP_MAX_SECONDS + 5):
        fresh = shown_again(client.post("/accounts/signup/", {**DATA, "rendered": old}), OPEN_A_WHILE)
        assert fresh != old
    with later(settings.SIGNUP_MAX_SECONDS + 9):
        assert client.post("/accounts/signup/", {**DATA, "rendered": fresh}).status_code == 302
    assert User.objects.filter(username="Frodo").exists()


@pytest.mark.parametrize("note", [None, "signup:1:nonsense", signing.TimestampSigner(salt="someone.else").sign("signup")])
def test_a_missing_or_forged_note_is_treated_as_a_stale_one(client, note):
    data = DATA if note is None else {**DATA, "rendered": note}
    shown_again(client.post("/accounts/signup/", data), OPEN_A_WHILE)


def test_a_form_filled_at_human_speed_works(client):
    stamp = stamp_from(client)
    with later(3):
        response = client.post("/accounts/signup/", {**DATA, "rendered": stamp})
    assert response.status_code == 302 and response["Location"] == "/accounts/confirm-email/"
    assert User.objects.filter(username="Frodo").exists() and len(mail.outbox) == 1


def test_one_note_makes_one_account(client):
    """R-39: fetched once, a note used to be good for every sign-up for six hours."""
    stamp = stamp_from(client)
    with later(3):
        assert client.post("/accounts/signup/", {**DATA, "rendered": stamp}).status_code == 302
        again = {**DATA, "username": "Sam", "email": "sam@example.com", "rendered": stamp}
        page = Browser().post("/accounts/signup/", again)
    assert page.status_code == 200 and OPEN_A_WHILE in page.content.decode()
    assert list(User.objects.values_list("username", flat=True)) == ["Frodo"]


def test_a_note_is_not_spent_by_a_form_with_some_other_mistake(client):
    stamp = stamp_from(client)
    with later(3):
        page = client.post("/accounts/signup/", {**DATA, "password2": "different", "rendered": stamp})
        assert page.status_code == 200 and OPEN_A_WHILE not in page.content.decode()
        assert client.post("/accounts/signup/", {**DATA, "rendered": stamp_in(page.content.decode())}).status_code == 302


# --- The honeypot, and Send Again after it ---------------------------------------------------

def test_the_honeypot_still_pretends_and_send_again_after_it_sends_nothing(client, settings):
    stamp = stamp_from(client)
    with later(3):
        response = client.post("/accounts/signup/", {**DATA, "email": "stranger@example.net", "website": "http://spam.example", "rendered": stamp})
    assert response["Location"] == "/accounts/confirm-email/" and not User.objects.exists() and not mail.outbox
    with later(settings.RESEND_SECONDS + 5):
        client.post("/accounts/confirm-email/send-again/")
    assert not mail.outbox  # used to mail "an account already exists" to an address that has none


def test_send_again_for_an_address_that_does_have_an_account_still_tells_its_owner(client, settings):
    make_user()  # frodo, frodo@example.com
    stamp = stamp_from(client)
    with later(3):
        client.post("/accounts/signup/", {**DATA, "username": "Sam", "rendered": stamp})
    assert len(mail.outbox) == 1 and "already" in mail.outbox[0].subject.lower()
    with later(settings.RESEND_SECONDS + 5):
        client.post("/accounts/confirm-email/send-again/")
    assert len(mail.outbox) == 2 and "already" in mail.outbox[1].subject.lower()


def test_losing_a_race_for_a_username_is_an_ordinary_message_not_a_server_error(client):
    """R-23: two forms for one name in the same instant both pass the "is it free?" check."""
    from allauth.account.adapter import DefaultAccountAdapter
    from django.db import IntegrityError

    stamp = stamp_from(client)
    with later(3), mock.patch.object(DefaultAccountAdapter, "save_user", side_effect=IntegrityError("Duplicate entry 'frodo'")):
        lost = client.post("/accounts/signup/", {**DATA, "rendered": stamp})
    assert lost.status_code == 302 and lost["Location"] == "/accounts/signup/"
    page = client.get("/accounts/signup/").content.decode()
    assert "taken a moment ago" in page and not User.objects.exists() and not mail.outbox
    with later(3):  # and the same note still works for the next try
        assert client.post("/accounts/signup/", {**DATA, "username": "Frodo2", "rendered": stamp})["Location"] == "/accounts/confirm-email/"


@pytest.mark.parametrize("registered", [True, False])
def test_a_sign_up_hashes_one_password_whether_or_not_the_address_has_an_account(client, registered):
    """R-24: otherwise the time the answer takes says which it was."""
    from accounts import allauth_forms
    from django.contrib.auth import base_user

    if registered:
        make_user()
    stamp = stamp_from(client)
    with later(3), mock.patch.object(allauth_forms, "make_password", wraps=allauth_forms.make_password) as extra, \
         mock.patch.object(base_user, "make_password", wraps=base_user.make_password) as real:
        client.post("/accounts/signup/", {**DATA, "username": "Sam", "rendered": stamp})
    assert extra.call_count + real.call_count == 1


def test_two_pages_opened_in_the_same_second_hold_different_stamps():
    """A stamp works once, so two people who open Register together must not share one."""
    from accounts.allauth_forms import SignupForm

    stamps = {SignupForm().fields["rendered"].initial for _ in range(20)}
    assert len(stamps) == 20
