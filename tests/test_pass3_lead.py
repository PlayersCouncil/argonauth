"""Seams between the third pass's fixes: things that needed more than one of them."""
import re

import pytest
from django.core import mail
from django.test import Client as Browser

from tests.helpers import PASSWORD, make_user, sign_up

pytestmark = pytest.mark.django_db


def test_a_password_refused_during_a_wait_is_still_in_its_box_and_a_wrong_one_is_not():
    make_user()
    browser = Browser()

    def password_box(password):
        page = browser.post("/accounts/login/", {"login": "frodo", "password": password}).content.decode()
        return re.search(r'<input[^>]*name="password"[^>]*>', page).group(0), page

    for _ in range(3):
        box, page = password_box("not the password")
        assert "value=" not in box  # checked and wrong: emptied as ever
    box, page = password_box(PASSWORD)
    assert "We haven&#x27;t checked that password" in page and f'value="{PASSWORD}"' in box


def test_forgot_password_never_hands_out_a_strangers_waiting_sign_up():
    """Anyone can sign up with someone else's address. A reset for an address nobody has
    verified goes to the sign-up this browser itself is waiting on, and to no other."""
    stranger = Browser()
    sign_up(stranger, username="Mallory", email="victim@example.com")
    sent = len(mail.outbox)
    Browser().post("/accounts/password/reset/", {"email": "victim@example.com"})
    assert len(mail.outbox) == sent + 1
    assert "Mallory" not in mail.outbox[-1].body and "/password/reset/key/" not in mail.outbox[-1].body
    # The browser that registered can still reset the sign-up it is waiting on
    stranger.post("/accounts/password/reset/", {"email": "victim@example.com"})
    assert "/password/reset/key/" in mail.outbox[-1].body
    # ...and the answer on the page is the same for both


def test_a_link_look_up_says_when_the_account_has_been_switched_off():
    """GEMP looks its aliases up every few minutes: this is how it learns to end a session."""
    from tests.helpers import basic, make_client

    from accounts.models import User
    from links.models import Link

    user = make_user()
    make_client(system="gemp")
    Link.objects.create(user=user, system="gemp", external_id="12345", external_name="Frodo", proof="password", is_primary=True)
    def looked_up():
        return Browser().get("/api/v1/links/12345", HTTP_AUTHORIZATION=basic()).json()

    assert looked_up()["active"] is True
    User.objects.filter(pk=user.pk).update(is_active=False)
    answer = looked_up()
    assert answer["linked"] is True and answer["active"] is False
