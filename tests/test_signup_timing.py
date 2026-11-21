"""Sign-up forms sent back faster than a person could fill them (mellon-plan 01, "Bots")."""
import re

import pytest
from django.core import mail, signing

from accounts.models import User

from .helpers import PASSWORD

pytestmark = pytest.mark.django_db

DATA = {
    "username": "Frodo", "email": "frodo@example.com", "display_name": "Frodo", "password1": PASSWORD,
    "password2": PASSWORD,
}


@pytest.fixture(autouse=True)
def timing_on(settings):
    settings.SIGNUP_MIN_SECONDS = 2


def stamp_from(client):
    page = client.get("/accounts/signup/").content.decode()
    return re.search(r'name="rendered" value="([^"]+)"', page).group(1)


def assert_fake_success(response):
    assert response.status_code == 302 and response["Location"] == "/accounts/confirm-email/"
    assert not User.objects.exists()
    assert not mail.outbox


def test_instant_submission_looks_like_success_and_does_nothing(client):
    assert_fake_success(client.post("/accounts/signup/", {**DATA, "rendered": stamp_from(client)}))


def test_missing_stamp_does_nothing(client):
    assert_fake_success(client.post("/accounts/signup/", DATA))


def test_forged_stamp_does_nothing(client):
    forged = signing.TimestampSigner(salt="someone.else").sign("signup")
    assert_fake_success(client.post("/accounts/signup/", {**DATA, "rendered": forged}))
    assert_fake_success(client.post("/accounts/signup/", {**DATA, "rendered": "signup:1:nonsense"}))


def test_stale_stamp_does_nothing(client, settings, monkeypatch):
    stamp = stamp_from(client)
    import time

    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + settings.SIGNUP_MAX_SECONDS + 5)
    assert_fake_success(client.post("/accounts/signup/", {**DATA, "rendered": stamp}))


def test_a_form_filled_at_human_speed_works(client, monkeypatch):
    stamp = stamp_from(client)
    import time

    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 3)
    response = client.post("/accounts/signup/", {**DATA, "rendered": stamp})
    assert response.status_code == 302
    assert User.objects.filter(username="Frodo").exists()
    assert len(mail.outbox) == 1


def test_real_and_fake_responses_are_indistinguishable(client, monkeypatch):
    fake = client.post("/accounts/signup/", {**DATA, "rendered": stamp_from(client)})
    stamp = stamp_from(client)
    import time

    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 3)
    real = client.post("/accounts/signup/", {**DATA, "rendered": stamp})
    assert (fake.status_code, fake["Location"]) == (real.status_code, real["Location"])
