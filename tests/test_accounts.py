import uuid

import pytest
from django.core import mail

from accounts.models import User

from .helpers import PASSWORD, sign_up, verify_latest

pytestmark = pytest.mark.django_db


def test_sign_up_creates_an_unverified_account_and_sends_mail(client):
    response = sign_up(client)
    assert response.status_code == 302
    user = User.objects.get(username="Frodo")
    assert isinstance(user.id, uuid.UUID)
    assert user.display_name == "Frodo Baggins"
    assert user.language == "en"
    assert not user.emailaddress_set.get().verified
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["frodo@example.com"]


def test_sign_up_does_not_log_in_before_verification(client):
    sign_up(client)
    assert client.get("/").status_code == 302  # profile bounces to sign-in


def test_login_is_blocked_until_the_email_is_verified(client):
    sign_up(client)
    client.logout()
    client.post("/accounts/login/", {"login": "Frodo", "password": PASSWORD})
    assert "_auth_user_id" not in client.session


@pytest.mark.parametrize("login", ["Frodo", "frodo", "frodo@example.com", "FRODO@example.com"])
def test_verified_account_signs_in_by_username_or_email(client, login):
    sign_up(client)
    verify_latest(client)
    client.logout()
    response = client.post("/accounts/login/", {"login": login, "password": PASSWORD})
    assert response.status_code == 302, response.content[:500]
    assert client.session["_auth_user_id"] == str(User.objects.get().pk)


@pytest.mark.parametrize(
    "username",
    ["ab", "a" * 31, "has space", "dot.ted", "ünïcode", "semi;colon", "@handle"],
)
def test_sign_up_refuses_usernames_outside_the_rules(client, username):
    response = sign_up(client, username=username)
    assert response.status_code == 200
    assert not User.objects.exists()


@pytest.mark.parametrize("username", ["abc", "a" * 30, "Bas_Melis-99", "---"])
def test_sign_up_accepts_usernames_inside_the_rules(client, username):
    assert sign_up(client, username=username).status_code == 302
    assert User.objects.filter(username=username).exists()


def test_usernames_are_unique_ignoring_case(client):
    sign_up(client, username="Frodo")
    client.logout()
    response = sign_up(client, username="FRODO", email="other@example.com")
    assert response.status_code == 200
    assert User.objects.count() == 1


def test_short_passwords_are_refused(client):
    response = sign_up(client, password1="elevenchars", password2="elevenchars")
    assert response.status_code == 200
    assert not User.objects.exists()


def test_sign_up_with_a_registered_email_reveals_nothing(client):
    sign_up(client)
    client.logout()
    response = sign_up(client, username="Sam", email="frodo@example.com")
    # Same redirect as a fresh sign-up; no second account
    assert response.status_code == 302
    assert User.objects.count() == 1


def test_the_owner_of_a_registered_email_is_told_someone_tried(client):
    from django.core.cache import cache

    sign_up(client)
    client.logout()
    cache.clear()  # past the one-email-per-address-every-three-minutes limit
    mail.outbox.clear()
    sign_up(client, username="Sam", email="frodo@example.com")
    assert len(mail.outbox) == 1 and mail.outbox[0].to == ["frodo@example.com"]
    assert "already" in mail.outbox[0].subject.lower()


def _signed_in(client, **kwargs):
    sign_up(client, **kwargs)
    verify_latest(client)
    client.logout()
    client.post("/accounts/login/", {"login": kwargs.get("username", "Frodo"), "password": PASSWORD})


def test_profile_requires_sign_in(client):
    response = client.get("/")
    assert response.status_code == 302
    assert response["Location"].startswith("/accounts/login/")


def test_profile_changes_names_and_language_but_never_the_id(client, settings):
    settings.USERNAME_CHANGES_ALLOWED = True
    _signed_in(client)
    before = User.objects.get().id
    response = client.post("/", {"username": "Underhill", "display_name": "Mr. Underhill", "language": "cs"})
    assert response.status_code == 302
    user = User.objects.get()
    assert (user.username, user.display_name, user.language) == ("Underhill", "Mr. Underhill", "cs")
    assert user.id == before


def test_profile_refuses_another_accounts_username_ignoring_case(client, settings):
    settings.USERNAME_CHANGES_ALLOWED = True
    _signed_in(client, username="Sam", email="sam@example.com")
    client.logout()
    _signed_in(client)
    response = client.post("/", {"username": "SAM", "display_name": "x", "language": "en"})
    assert response.status_code == 200
    assert User.objects.filter(username="Frodo").exists()


def test_profile_refuses_usernames_outside_the_rules(client, settings):
    settings.USERNAME_CHANGES_ALLOWED = True
    _signed_in(client)
    response = client.post("/", {"username": "no spaces", "display_name": "x", "language": "en"})
    assert response.status_code == 200
    assert User.objects.get().username == "Frodo"


def test_emails_are_signed_by_argonauth_not_by_a_hostname(client, settings):
    sign_up(client)
    body = mail.outbox[0].body
    assert "Hello from" not in body and "Thank you for using" not in body
    assert "Argonauth, your Player's Council account" in body
    assert body.rstrip().endswith("Argonauth, your Player's Council account\n" + settings.SITE_URL)
    assert mail.outbox[0].subject.startswith("[Argonauth] ")
    assert mail.outbox[0].from_email == "Argonauth <accounts@lotrtcgpc.net>"
