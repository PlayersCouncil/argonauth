"""The button that submits an emailed code waits five seconds from when the code was
sent, counting down, and is an ordinary button after that (Ketura, 2026-11-24)."""
import re
import time
from unittest import mock

import pytest
from django.test import Client as Browser

from .helpers import dummy_login, make_user

pytestmark = pytest.mark.django_db
PAGE = "/accounts/connect-existing/"


def code_button(html, inside):
    form = re.search(inside, html, re.S).group(0)
    return re.search(r"<button[^>]*type=\"submit\"[^>]*>", form).group(0)


def later(seconds):
    return mock.patch("time.time", return_value=time.time() + seconds)


def test_the_connect_code_button_counts_down_from_the_moment_the_code_was_sent():
    make_user()
    browser = Browser()
    assert dummy_login(browser, 1, "frodo@example.com")["Location"] == PAGE
    browser.post(PAGE, {"action": "send_code"})
    form = r'<form[^>]*id="connect-code-form".*?</form>'
    assert 'data-countdown="5"' in code_button(browser.get(PAGE).content.decode(), form)
    with later(3):
        assert 'data-countdown="2"' in code_button(browser.get(PAGE).content.decode(), form)
    with later(5.5):
        assert "data-countdown" not in code_button(browser.get(PAGE).content.decode(), form)
    # A new code is a new email: the wait starts again. No other button on the page ever waits.
    with later(60):
        browser.post(PAGE, {"action": "send_code"})
        page = browser.get(PAGE).content.decode()
        assert 'data-countdown="5"' in code_button(page, form) and page.count("data-countdown") == 1


def test_so_does_the_button_for_the_code_that_stands_in_for_a_password():
    sam = make_user("sam")
    sam.set_unusable_password()
    sam.save()
    browser = Browser()
    browser.force_login(sam)
    sent = browser.post("/accounts/reauthenticate/code/", {"recipient": "sam@example.com"}, follow=True)
    form = r'<form[^>]*action="\s*/accounts/reauthenticate/code/confirm/\s*".*?</form>'
    assert 'data-countdown="5"' in code_button(sent.content.decode(), form)
    with later(6):
        page = browser.get("/accounts/reauthenticate/code/confirm/").content.decode()
        assert "data-countdown" not in page


def test_no_other_confirm_button_waits(client):
    client.force_login(make_user())
    for path in ("/", "/accounts/email/", "/accounts/password/change/", "/accounts/reauthenticate/"):
        assert "data-countdown" not in client.get(path, follow=True).content.decode()
