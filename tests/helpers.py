import re

from django.core import mail

PASSWORD = "correct horse battery staple"


def sign_up(client, username="Frodo", email="frodo@example.com", display_name="Frodo Baggins", **extra):
    data = {
        "username": username,
        "email": email,
        "display_name": display_name,
        "password1": PASSWORD,
        "password2": PASSWORD,
        **extra,
    }
    return client.post("/accounts/signup/", data)


def verification_link():
    """The confirmation URL from the most recent email."""
    match = re.search(r"https?://\S+/accounts/confirm-email/\S+", mail.outbox[-1].body)
    assert match, mail.outbox[-1].body
    return match.group(0)


def verify_latest(client):
    url = verification_link()
    response = client.post(url)  # allauth confirms on POST
    assert response.status_code == 302, response.status_code
