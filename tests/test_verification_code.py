"""A code as well as a link in the verification email, for someone on their way into an
app (Ketura, 2026-11-24): typed on the waiting page it verifies, signs in and carries
straight on, in the browser that began. Nobody heading to no app sees a code at all."""
import re
import time
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import mail
from django.test import Client as Browser

from allauth.account.models import EmailAddress

from accounts import verification
from accounts.models import User

from .helpers import PASSWORD, authorize, make_client, make_user, sign_up

pytestmark = pytest.mark.django_db
PAGE = "/accounts/confirm-email/"
ENTER = "/accounts/confirm-email/code/"


def later(seconds):
    return mock.patch("time.time", return_value=time.time() + seconds)


def code_in(message):
    found = re.search(r"^\s{4}(\d{6})$", message.body, re.M)
    return found.group(1) if found else None


def on_the_way_into_an_app(**person):
    """A browser sent here by an app, registering. Returns (browser, the app's request)."""
    make_client()
    browser = Browser()
    to_sign_in, _ = authorize(browser)
    request = parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]
    assert sign_up(browser, next=request, **person)["Location"] == PAGE
    return browser, request


def test_the_email_has_a_code_and_the_link_and_the_code_carries_straight_on_to_the_app():
    browser, request = on_the_way_into_an_app()
    message = mail.outbox[-1]
    code = code_in(message)
    assert code and "/accounts/confirm-email/" in message.body and "15 minutes" in message.body
    assert re.search(r"carry straight on to \S", message.body)
    page = browser.get(PAGE).content.decode()
    assert 'id="verification-code-form"' in page and "Enter it here to carry straight on to" in page
    assert 'data-countdown="5"' in re.search(r'<form[^>]*id="verification-code-form".*?</form>', page, re.S).group(0)
    done = browser.post(ENTER, {"code": code})
    assert done["Location"] == request
    assert EmailAddress.objects.get(email="frodo@example.com").verified and "_auth_user_id" in browser.session
    assert "code=" in browser.get(request)["Location"]  # the app gets its sign-in


def test_registering_here_directly_gets_the_link_alone(client):
    sign_up(client)
    assert code_in(mail.outbox[-1]) is None and "Your code" not in mail.outbox[-1].body
    assert "verification-code-form" not in client.get(PAGE).content.decode()
    assert client.post(ENTER, {"code": "123456"}).status_code == 302
    assert not EmailAddress.objects.get(email="frodo@example.com").verified


def test_the_link_in_the_same_email_still_works_from_another_browser():
    browser, _ = on_the_way_into_an_app()
    link = re.search(r"https?://\S+/accounts/confirm-email/\S+", mail.outbox[-1].body).group(0)
    assert Browser().post(link, {"password": PASSWORD}).status_code == 302
    assert EmailAddress.objects.get(email="frodo@example.com").verified
    # ...and the waiting tab moves on, code box and all, into the app (Q-07)
    assert browser.post(ENTER, {"code": code_in(mail.outbox[-1])})["Location"].startswith("/identity/o/authorize?")


def test_a_wrong_code_says_so_and_five_of_them_end_that_code():
    browser, _ = on_the_way_into_an_app()
    code = code_in(mail.outbox[-1])
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(4):
        assert "isn&#x27;t the code" in browser.post(ENTER, {"code": wrong}, follow=True).content.decode()
    assert "can no longer be used" in browser.post(ENTER, {"code": wrong}, follow=True).content.decode()
    assert "can no longer be used" in browser.post(ENTER, {"code": code}, follow=True).content.decode()
    assert not EmailAddress.objects.get(email="frodo@example.com").verified
    assert "verification-code-form" not in browser.get(PAGE).content.decode()
    # Send Again brings a new code, and the box back
    with later(verification.settings.RESEND_SECONDS + 5):
        browser.post("/accounts/confirm-email/send-again/")
        fresh = code_in(mail.outbox[-1])
        assert fresh and "verification-code-form" in browser.get(PAGE).content.decode()
        assert browser.post(ENTER, {"code": fresh}).status_code == 302
    assert EmailAddress.objects.get(email="frodo@example.com").verified


def test_a_code_works_in_the_browser_that_registered_and_nowhere_else_and_not_for_ever():
    browser, _ = on_the_way_into_an_app()
    code = code_in(mail.outbox[-1])
    assert Browser().post(ENTER, {"code": code}).status_code == 302
    assert not EmailAddress.objects.get(email="frodo@example.com").verified
    with later(verification.CODE_LIFETIME + 1):
        assert "can no longer be used" in browser.post(ENTER, {"code": code}, follow=True).content.decode()
    assert not EmailAddress.objects.get(email="frodo@example.com").verified


def test_wrong_codes_for_one_account_are_bounded_across_every_code_sent(settings):
    browser, _ = on_the_way_into_an_app()
    start = time.time()
    said = []
    for round_ in range(6):
        with mock.patch("time.time", return_value=start + round_ * (settings.RESEND_SECONDS + 5)):
            browser.post("/accounts/confirm-email/send-again/")
            for _ in range(5):
                said.append(browser.post(ENTER, {"code": "000000"}, follow=True).content.decode())
    refused = ["Too many wrong codes today" in page for page in said]
    # Twenty guesses were weighed (four codes' worth); the twentieth wrong one is told so
    assert refused.index(True) == verification.WRONG_CODES_A_DAY - 1 and "The link in the email still works." in said[20]
    with mock.patch("time.time", return_value=start + 7 * (settings.RESEND_SECONDS + 5)):
        outbox = len(mail.outbox)
        browser.post("/accounts/confirm-email/send-again/")
        # The email still goes, with its link, but carries no code: one would only be refused
        assert len(mail.outbox) == outbox + 1 and code_in(mail.outbox[-1]) is None
        page = browser.get("/accounts/confirm-email/").content.decode()
        assert "no code will work for this address until tomorrow. The link in the email still works." in page
        assert 'id="verification-code-form"' not in page
    assert not EmailAddress.objects.get(email="frodo@example.com").verified


def test_the_days_wrong_codes_are_counted_for_the_address_whoever_signs_up_with_it(settings):
    """Re-check S-04: counted per account, every new sign-up with the same address brought
    twenty more guesses."""
    first, _ = on_the_way_into_an_app()
    step = settings.RESEND_SECONDS + 5
    for round_ in range(4):
        with later(round_ * step):
            first.post("/accounts/confirm-email/send-again/")
            for _ in range(5):
                first.post(ENTER, {"code": "000000"})
    with later(5 * step):
        second, _ = on_the_way_into_an_app(username="Squatter")
        assert code_in(mail.outbox[-1]) is None
        assert "Too many wrong codes today" in second.post(ENTER, {"code": "123456"}, follow=True).content.decode()
    assert not EmailAddress.objects.filter(verified=True).exists()


def test_simultaneous_guesses_at_one_code_cannot_all_be_weighed():
    """The five tries of a code are counted in the limiter's table, not in the session:
    twenty-five wrong guesses sent together used to leave the count at one."""
    from accounts import codes
    from argonauth import ratelimit

    browser, _ = on_the_way_into_an_app()
    digest = browser.session["code:verify-email"]["digest"]
    stale_session = dict(browser.session["code:verify-email"])  # what each of a burst would have read
    for _ in range(5):
        browser.post(ENTER, {"code": "000000"})
    assert ratelimit.used(codes.TRIES, digest) == 5
    # A request still holding the old session state gets no sixth try
    session = browser.session
    session["code:verify-email"] = stale_session
    session.save()
    right = code_in(mail.outbox[-1])
    assert "can no longer be used" in browser.post(ENTER, {"code": right}, follow=True).content.decode()
    assert not EmailAddress.objects.get(email="frodo@example.com").verified


def test_signing_in_before_verifying_on_the_way_into_an_app_gets_a_code_too(client):
    sign_up(client)  # registered directly, some other day: the link alone
    make_client()
    browser = Browser()
    to_sign_in, _ = authorize(browser)
    request = parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]
    with later(120):
        waiting = browser.post(to_sign_in["Location"], {"login": "Frodo", "password": PASSWORD, "next": request})
        assert waiting["Location"] == PAGE
        code = code_in(mail.outbox[-1])
        assert code and browser.post(ENTER, {"code": code})["Location"] == request


def test_an_address_that_already_has_an_account_shows_the_same_box_and_accepts_nothing():
    make_user("sam")
    browser, _ = on_the_way_into_an_app(username="Imposter", email="sam@example.com")
    assert User.objects.count() == 1 and code_in(mail.outbox[-1]) is None  # the owner is told; no code is sent
    page = browser.get(PAGE).content.decode()
    assert 'id="verification-code-form"' in page
    for _ in range(4):
        assert "isn&#x27;t the code" in browser.post(ENTER, {"code": "123456"}, follow=True).content.decode()
    assert "can no longer be used" in browser.post(ENTER, {"code": "123456"}, follow=True).content.decode()
    assert "_auth_user_id" not in browser.session
