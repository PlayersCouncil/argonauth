"""Fourth pass, the `verify` round: mail sent after the answer (W-04), social sign-ups that
replace a waiting one (W-20), the confirmation link opened in another browser (W-22, U4-02,
U4-04, M4-01 to M4-03), and the waiting page and its emails (U4-08, U4-12, U4-14, U4-17,
M4-06, M4-07)."""
import logging
import queue
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import mail
from django.core.cache import cache
from django.test import Client as Browser
from django.test import RequestFactory

from allauth.account.models import EmailAddress
from allauth.core import context as allauth_context

from accounts.models import User
from argonauth import mailout
from tests.helpers import PASSWORD, authorize, dummy_login, make_client, make_user, sign_up

pytestmark = pytest.mark.django_db

SLOW = "tests.test_pass4_verify.SlowRelay"
BROKEN = "tests.test_pass4_verify.BrokenRelay"


class SlowRelay:
    """A relay on the internet: each conversation takes SECONDS. Keeps what it was given."""

    SECONDS = 0.3
    sent = []

    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        time.sleep(self.SECONDS)
        SlowRelay.sent.extend(messages)
        return len(messages)


class BrokenRelay:
    """A relay that refuses every mail, except (when `admins_get_through`) the admins' own."""

    admins_get_through = True
    tried = []
    sent = []

    def __init__(self, *args, fail_silently=False, **kwargs):
        self.fail_silently = fail_silently

    def send_messages(self, messages):
        BrokenRelay.tried.extend(messages)
        for message in messages:
            if not (BrokenRelay.admins_get_through and message.to == ["admin@example.org"]):
                if self.fail_silently:
                    return 0
                raise ConnectionRefusedError("the relay is down")
            BrokenRelay.sent.append(message)
        return len(messages)


@pytest.fixture(autouse=True)
def _relays():
    SlowRelay.sent, BrokenRelay.tried, BrokenRelay.sent = [], [], []
    BrokenRelay.admins_get_through = True
    yield
    mailout.wait_until_sent(10)


def timed(fn):
    started = time.perf_counter()
    response = fn()
    return time.perf_counter() - started, response


# --- W-04: no answer waits on the mail relay ----------------------------------------


def test_forgot_password_answers_before_the_mail_is_sent(settings):
    settings.EMAIL_BACKEND = SLOW
    make_user("frodo")
    make_user("sam")
    # The first request of a process loads its templates: not what is measured here
    Browser().post("/accounts/password/reset/", {"email": "sam@example.com"})
    assert mailout.wait_until_sent(5)
    SlowRelay.sent.clear()
    seconds, response = timed(lambda: Browser().post("/accounts/password/reset/", {"email": "frodo@example.com"}))
    assert response.status_code == 302
    assert seconds < SlowRelay.SECONDS, seconds
    assert SlowRelay.sent == []  # not yet: it goes after the answer
    assert mailout.wait_until_sent(5)
    assert [m.to for m in SlowRelay.sent] == [["frodo@example.com"]]


def test_a_capped_mail_and_one_that_goes_take_the_same_time(settings):
    """The third Forgot Password of the day for an unknown address sends nothing (two a day);
    for a registered one the reset link goes every time. Both answer in the same time."""
    settings.EMAIL_BACKEND = SLOW
    make_user("frodo")
    took = {}
    for address in ("frodo@example.com", "nobody@example.com"):
        for n in range(3):
            cache.clear()  # three a minute per address: as if a minute apart
            took[address], _ = timed(
                lambda: Browser(REMOTE_ADDR=f"198.51.100.{10 + n}").post("/accounts/password/reset/", {"email": address})
            )
    assert mailout.wait_until_sent(10)
    # the cap did hold: 3 reset links, 2 "no account" mails
    assert sorted(m.to[0] for m in SlowRelay.sent) == ["frodo@example.com"] * 3 + ["nobody@example.com"] * 2
    assert took["frodo@example.com"] < SlowRelay.SECONDS and took["nobody@example.com"] < SlowRelay.SECONDS, took
    assert abs(took["frodo@example.com"] - took["nobody@example.com"]) < 0.1, took


def test_registering_with_a_new_or_a_registered_address_takes_the_same_time(settings):
    settings.EMAIL_BACKEND = SLOW
    make_user("frodo")
    sign_up(Browser(REMOTE_ADDR="198.51.100.29"), username="Warm", email="warm@example.com")  # templates loaded
    took = {}
    for address, tries in (("frodo@example.com", 3), ("new@example.com", 1)):
        for n in range(tries):
            cache.clear()
            took[address], _ = timed(lambda: sign_up(Browser(REMOTE_ADDR=f"198.51.100.{20 + n}"), username=f"Probe{address[:3]}{n}", email=address))
    assert took["new@example.com"] < SlowRelay.SECONDS, took
    assert abs(took["frodo@example.com"] - took["new@example.com"]) < 0.1, took


def _in_a_request(fn):
    request = RequestFactory().get("/")
    with allauth_context.request_context(request):
        result = fn()
    mailout._after_response(None)  # the response has gone
    return result


def test_a_mail_that_fails_after_the_answer_is_logged(settings, caplog):
    settings.EMAIL_BACKEND = BROKEN
    settings.ADMINS = []  # (the report to the admins is the next test's: in this thread it would use the database)
    with caplog.at_level(logging.INFO, logger="argonauth.mailout"):
        _in_a_request(lambda: mailout.send_mail("[PC Account] Password Reset", "body", None, ["frodo@example.com"]))
        assert mailout.wait_until_sent(5)
    failures = [r for r in caplog.records if r.name == "argonauth.mailout" and r.levelno == logging.ERROR]
    assert [r.getMessage() for r in failures] == ["A mail was not sent: [PC Account] Password Reset"]
    assert failures[0].threadName == "send-mail"


def test_a_mail_that_failed_reaches_the_admins_as_a_failing_page_does(settings):
    from django.core.mail import EmailMessage, get_connection

    settings.EMAIL_BACKEND = BROKEN
    settings.ADMINS = [("Admin", "admin@example.org")]
    settings.DEBUG = False
    message = EmailMessage("[PC Account] Password Reset", "body", None, ["frodo@example.com"])
    mailout._deliver((get_connection(), message, False, None))  # what the sending thread does with its last try
    assert len(BrokenRelay.sent) == 1
    report = BrokenRelay.sent[0]
    assert "A mail was not sent: [PC Account] Password Reset" in report.subject
    assert "frodo@example.com" not in report.subject


def test_a_failing_mail_to_the_admins_is_not_mailed_about(settings, caplog):
    settings.EMAIL_BACKEND = BROKEN
    BrokenRelay.admins_get_through = False
    settings.ADMINS = [("Admin", "admin@example.org")]
    settings.DEBUG = False
    with caplog.at_level(logging.INFO, logger="argonauth.mailout"):
        _in_a_request(lambda: mailout.mail_admins("ERROR: Failure on accounts/login/", "body", fail_silently=True))
        assert mailout.wait_until_sent(5)
    assert len(BrokenRelay.tried) == 1  # once, and no mail about it
    assert [r.levelno for r in caplog.records if r.name == "argonauth.mailout"] == [logging.WARNING]


def test_outside_a_request_mail_is_sent_at_once_and_a_failure_is_raised(settings):
    """Management commands and cron send before they exit, and know if it failed."""
    settings.EMAIL_BACKEND = SLOW
    mailout.send_mail("Subject", "body", None, ["frodo@example.com"])
    assert len(SlowRelay.sent) == 1
    settings.EMAIL_BACKEND = BROKEN
    with pytest.raises(ConnectionRefusedError):
        mailout.send_mail("Subject", "body", None, ["frodo@example.com"])


def test_one_sending_thread_for_the_process(settings):
    settings.EMAIL_BACKEND = SLOW
    SlowRelay.SECONDS = 0.01
    try:
        for n in range(5):
            _in_a_request(lambda: mailout.send_mail("Subject", "body", None, [f"p{n}@example.com"]))
        assert mailout.wait_until_sent(5)
    finally:
        SlowRelay.SECONDS = 0.3
    assert len(SlowRelay.sent) == 5
    assert [t.name for t in threading.enumerate()].count("send-mail") == 1


def test_a_full_queue_sends_in_place_rather_than_losing_the_mail(settings):
    settings.EMAIL_BACKEND = SLOW
    SlowRelay.SECONDS = 0
    full = queue.Queue(maxsize=1)
    full.put("something already waiting")
    real_queue, real_start = mailout._queue, mailout._start
    mailout._queue, mailout._start = full, lambda: None
    try:
        _in_a_request(lambda: mailout.send_mail("Subject", "body", None, ["frodo@example.com"]))
    finally:
        mailout._queue, mailout._start = real_queue, real_start
        SlowRelay.SECONDS = 0.3
    assert len(SlowRelay.sent) == 1


def test_stopping_the_process_sends_what_is_waiting_first(settings):
    settings.EMAIL_BACKEND = SLOW
    _in_a_request(lambda: mailout.send_mail("Subject", "body", None, ["frodo@example.com"]))
    mailout._drain()  # what atexit runs as gunicorn's worker stops
    assert len(SlowRelay.sent) == 1


def test_stopping_the_process_says_what_could_not_be_sent_in_time(settings, caplog):
    settings.EMAIL_BACKEND = SLOW
    settings.MAIL_DRAIN_SECONDS = 0.05
    _in_a_request(lambda: mailout.send_mail("Subject", "body", None, ["frodo@example.com"]))
    with caplog.at_level(logging.ERROR, logger="argonauth.mailout"):
        mailout._drain()
    assert "1 mail(s) were not sent: the process stopped first" in caplog.text


def test_every_mail_of_the_site_goes_through_the_one_sender():
    """No module sends mail by itself (W-04): every send is argonauth.mailout's."""
    import pathlib

    app = pathlib.Path(mailout.__file__).resolve().parent.parent
    offenders = []
    for path in app.rglob("*.py"):
        if "migrations" in path.parts or path.name == "mailout.py":
            continue
        text = path.read_text()
        if re.search(r"from django\.core\.mail import [^\n]*\b(send_mail|mail_admins|send_mass_mail)\b|\.send\(\)|super\(\)\.send_mail\(", text):
            offenders.append(str(path.relative_to(app)))
    assert offenders == []


# --- W-20: social sign-ups replace a waiting one as password sign-ups do -------------------

X = "someone@example.org"


def _social_sign_up(uid, email=X, browser=None, next_url=None):
    browser = browser or Browser(REMOTE_ADDR=f"198.51.100.{60 + uid % 100}")
    response = dummy_login(browser, uid, email, verified=False, next_url=next_url)
    assert response["Location"].startswith("/accounts/3rdparty/signup/")
    answer = browser.post(response["Location"], {"username": f"Social{uid}", "display_name": "S"})
    assert answer.status_code == 302, answer.content[:2000]
    return browser, answer


def test_two_newer_social_sign_ups_replace_a_waiting_sign_up_for_a_new_address():
    first = Browser(REMOTE_ADDR="198.51.100.50")
    sign_up(first, username="First", email=X)
    for uid in (801, 802):
        cache.clear()
        _social_sign_up(uid)
    assert first.get("/accounts/confirm-email/status/").json() == {"state": "replaced"}
    assert "This sign-up was replaced by a newer one" in first.get("/accounts/confirm-email/").content.decode()
    assert not User.objects.filter(username="First").exists()


def test_a_waiting_social_sign_up_is_replaced_by_two_newer_sign_ups():
    social, _ = _social_sign_up(811)
    for n in range(2):
        cache.clear()
        sign_up(Browser(REMOTE_ADDR=f"198.51.100.{70 + n}"), username=f"Newer{n}", email=X)
    assert social.get("/accounts/confirm-email/status/").json() == {"state": "replaced"}
    assert not User.objects.filter(username="Social811").exists()


# --- U4-04, M4-02: the wait on the confirmation link and "You Already Have An Account" -------

WRONG = "not the password at all"


def _link_in(message):
    found = re.search(r"https?://[^/\s]+(/accounts/confirm-email/[-:\w]+/(?:\?app=\S+)?)", message.body)
    return found.group(1)


def _countdown(page):
    found = re.search(r'data-countdown="(\d+)" data-countdown-words="([^"]*)"', page)
    return (int(found.group(1)), found.group(2)) if found else None


def test_the_confirmation_link_says_the_wait_when_it_starts_counts_it_down_and_keeps_a_refused_password():
    sign_up(Browser(), username="Waiter", email="waiter@example.org")
    link = _link_in(mail.outbox[-1])
    phone = Browser()
    for n in range(10):
        answer = phone.post(link, {"password": WRONG})
        assert answer.status_code == 302  # a wrong password: back to the link (U3-09)
        page = phone.get(link).content.decode()
        if "Try again in" in page:
            break
    else:
        raise AssertionError("no wait started")
    # The wrong password that started the wait says so, and the button counts it down
    assert re.search(r"That isn&#x27;t the password for this account\. Try again in \d+ seconds?\.", page)
    seconds, words = _countdown(page)
    assert 0 < seconds and words.split("|")[0] == "0 seconds"
    # The right password during the wait is not checked: said at once, and still in its box
    refused = phone.post(link, {"password": PASSWORD})
    assert refused.status_code == 200
    page = refused.content.decode()
    assert "We haven&#x27;t checked that password" in page
    assert re.search(r'<input type="password" name="password" value="correct horse battery staple"', page)
    assert _countdown(page) is not None
    assert not EmailAddress.objects.get(email="waiter@example.org").verified


@pytest.fixture
def held():
    make_user("frodo")
    browser = Browser()
    response = dummy_login(browser, 77, "frodo@example.com")
    assert response["Location"] == "/accounts/connect-existing/"
    return browser


def test_you_already_have_an_account_says_the_wait_counts_it_down_and_keeps_a_refused_password(held):
    page_url = "/accounts/connect-existing/"
    for n in range(10):
        page = held.post(page_url, {"action": "password", "pw-password": WRONG}).content.decode()
        if "Try again in" in page:
            break
    else:
        raise AssertionError("no wait started")
    assert re.search(r'id="id_pw-password_error"[^>]*>\s*<li>That isn&#x27;t the password for this account\. Try again in', page) or re.search(
        r"That isn&#x27;t the password for this account\. Try again in \d+ seconds?\.", page
    )
    assert _countdown(page) is not None
    refused = held.post(page_url, {"action": "password", "pw-password": PASSWORD}).content.decode()
    assert "We haven&#x27;t checked that password" in refused
    # beside the box, not at the top of the form, and still in it
    assert '<ul class="errorlist nonfield"' not in refused
    assert re.search(r'name="pw-password" value="correct horse battery staple"', refused)
    assert _countdown(refused) is not None


# --- M4-03, U4-14: the confirmation page for a new sign-up and for an added address -----------


def test_a_new_sign_ups_link_elsewhere_offers_no_password_reset_and_says_what_works():
    sign_up(Browser(), username="NewOne", email="newone@example.org")
    page = Browser().get(_link_in(mail.outbox[-1])).content.decode()
    assert "Forgot your password?" not in page
    assert "Don't know the password? Open this link in the browser you registered in: there it needs no password." in page
    assert "If you can't, <a href=\"/accounts/signup/\">register again</a>." in page
    assert "Registered in another browser?" in page


def test_an_added_addresss_link_elsewhere_says_added_and_offers_the_reset():
    from allauth.account.models import EmailConfirmationHMAC

    frodo = make_user("frodo")
    added = EmailAddress.objects.create(user=frodo, email="second@example.org", verified=False, primary=False)
    page = Browser().get(f"/accounts/confirm-email/{EmailConfirmationHMAC.create(added).key}/").content.decode()
    assert "<strong>Added this address in another browser?</strong> The easiest way: open this link in that browser." in page
    assert "Registered in another browser?" not in page
    assert "Forgot your password?" in page


def test_forgot_password_from_another_browser_tells_the_mailbox_a_sign_up_is_waiting():
    sign_up(Browser(), username="Forgetful", email="forgetful@example.org")
    mail.outbox.clear()
    phone, stranger = Browser(), Browser()
    answers = [b.post("/accounts/password/reset/", {"email": e}) for b, e in ((phone, "forgetful@example.org"), (stranger, "nobody@example.org"))]
    assert [a["Location"] for a in answers] == ["/accounts/password/reset/done/"] * 2
    waiting, unknown = mail.outbox
    assert "A sign-up with this address is waiting to be confirmed" in waiting.body
    assert "No PC account uses this address" not in waiting.body
    assert "No PC account uses this address" in unknown.body
    assert "A sign-up with this address is waiting" not in unknown.body
    assert waiting.subject == unknown.subject


# --- M4-06: a social sign-up on the way into an app gets the code ----------------------------


def _next_for_app(browser):
    to_sign_in, _ = authorize(browser)
    return parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]


def test_a_social_sign_up_on_the_way_into_an_app_gets_the_code_and_the_app_named_in_its_link():
    make_client()
    laptop = Browser()
    onward = _next_for_app(laptop)
    _social_sign_up(821, email="quiet@example.org", browser=laptop, next_url=onward)
    sent = mail.outbox[-1]
    code = re.search(r"^\s{4}(\d{6})$", sent.body, re.M)
    assert code, sent.body
    assert "?app=" in _link_in(sent)
    page = laptop.get("/accounts/confirm-email/").content.decode()
    assert "Code From The Email" in page and "Gemp" in page
    done = laptop.post("/accounts/confirm-email/code/", {"code": code.group(1)})
    assert done["Location"] == onward  # straight on into the app
    assert laptop.session["_auth_user_id"] == str(User.objects.get(username="Social821").pk)


# --- The waiting page: M4-07, U4-12, U4-08, and a wrong code kept in its box ------------------

WAITING = "/accounts/confirm-email/"


def _into_app(username, email):
    make_client()
    browser = Browser(REMOTE_ADDR="198.51.100.90")
    onward = _next_for_app(browser)
    sign_up(browser, username=username, email=email, next=onward)
    return browser


def test_with_a_code_box_the_waiting_page_leads_with_the_code():
    browser = _into_app("Coder", "coder@example.org")
    page = browser.get(WAITING).content.decode()
    assert "We have sent an email with a code to <strong translate=\"no\">coder@example.org</strong>. Type the code below to carry on to <strong translate=\"no\">Gemp</strong>." in page
    assert "Follow the link in it to finish" not in page
    # ...and with no app, the link is the way, as before
    direct = Browser()
    sign_up(direct, username="Direct", email="direct@example.org")
    assert "Follow the link in it to finish" in direct.get(WAITING).content.decode()


def test_a_wrong_code_stays_in_its_box():
    browser = _into_app("Typo", "typo@example.org")
    browser.post("/accounts/confirm-email/code/", {"code": "123457"})
    page = browser.get(WAITING).content.decode()
    assert "That isn&#x27;t the code from the email" in page or "That isn't the code from the email" in page
    assert re.search(r'id="id_verification_code"[^>]*value="123457"', page)
    # said once: the next look is clean
    assert 'value="123457"' not in browser.get(WAITING).content.decode()


def test_with_the_mail_held_back_neither_send_again_nor_carry_on_is_offered(settings):
    settings.MAIL_CAUSED_PER_ADDRESS = (0, 86400)
    browser = Browser(REMOTE_ADDR="198.51.100.91")
    sign_up(browser, username="Held", email="held@example.org")
    page = browser.get(WAITING).content.decode()
    assert "No email was sent" in page
    assert "Send Again" not in page and "Carry on here" not in page
    # Once mail can go again (tomorrow), Send Again is back
    settings.MAIL_CAUSED_PER_ADDRESS = (100, 86400)
    assert "Send Again" in browser.get(WAITING).content.decode()


def test_register_again_after_a_replaced_sign_up_has_the_address_and_display_name_filled_in():
    first = Browser(REMOTE_ADDR="198.51.100.92")
    sign_up(first, username="First", email=X, display_name="Elanor Gamgee")
    for n in range(2):
        cache.clear()
        sign_up(Browser(REMOTE_ADDR=f"198.51.100.{93 + n}"), username=f"Newer{n}", email=X)
    waiting_page = first.get(WAITING).content.decode()
    assert "<h1>This Sign-Up Was Replaced</h1>" in waiting_page
    form = first.get("/accounts/signup/").content.decode()
    assert re.search(r'name="email" value="someone@example.org"', form)
    assert re.search(r'name="display_name" value="Elanor Gamgee"', form)
    assert not re.search(r'name="username" value=', form)
    # A browser whose sign-up was not replaced gets an empty form
    other = Browser()
    sign_up(other, username="Waiting", email="waiting@example.org")
    assert 'value="waiting@example.org"' not in other.get("/accounts/signup/").content.decode()


# --- U4-17: the waiting page asks often enough to move on soon after a confirmation elsewhere ---

POLL_HARNESS = r"""
// Runs argonauth.js's waiting-page poll against stand-ins; prints the delays between asks
const fs = require("fs");
let now = 0, timers = [], asks = [];
global.Date = { now: () => now };
const doc = {
  visibilityState: "visible",
  addEventListener() {},
  querySelectorAll() { return []; },
  querySelector(sel) { return sel === "[data-waiting-status]" ? { dataset: { waitingStatus: "/s" } } : null; },
  body: { dataset: {} },
  getElementById() { return null; },
};
global.document = doc;
global.window = { fetch: true, location: { reload() {} } };
global.fetch = () => { asks.push(now); return { then(ok) { const r = ok({ ok: true, json: () => ({ state: "waiting" }) }); return { then(f) { f(r); } }; } }; };
global.setTimeout = (fn, ms) => { timers.push([now + ms, fn]); return timers.length; };
global.clearTimeout = () => {};
global.NodeFilter = {};
eval(fs.readFileSync(process.argv[2], "utf8"));
while (now < 15 * 60 * 1000 && timers.length) {
  timers.sort((a, b) => a[0] - b[0]);
  const [at, fn] = timers.shift();
  now = at; fn();
}
console.log(JSON.stringify(asks));
"""


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="needs node to run the page's script")
def test_the_waiting_page_asks_at_least_every_ten_seconds_for_its_first_five_minutes(tmp_path):
    import json
    import pathlib
    import subprocess

    from django.conf import settings as django_settings

    harness = tmp_path / "poll.js"
    harness.write_text(POLL_HARNESS)
    script = pathlib.Path(django_settings.BASE_DIR) / "static" / "argonauth.js"
    asks = json.loads(subprocess.run(["node", str(harness), str(script)], capture_output=True, text=True, check=True).stdout)
    gaps = [(b, b - a) for a, b in zip([0] + asks, asks)]
    assert max(gap for at, gap in gaps if at <= 300_000) <= 10_000
    assert max(gap for at, gap in gaps) <= 30_000
    assert len([at for at in asks if at > 600_000]) <= 11  # and backs off after that: two a minute


# --- Decision 17 and N5-L2-01: mail tried again, counted when it fails for good, and in order -------

class FlakyRelay:
    """Refuses for now (421) the first `refusals` sends, then takes them."""

    refusals = 2
    tried = 0
    sent = []

    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        import smtplib

        FlakyRelay.tried += 1
        if FlakyRelay.tried <= FlakyRelay.refusals:
            raise smtplib.SMTPServerDisconnected("421 try again later")
        FlakyRelay.sent.extend(messages)
        return len(messages)


def test_a_mail_refused_for_now_is_tried_again_and_gets_through(settings):
    settings.EMAIL_BACKEND = "tests.test_pass4_verify.FlakyRelay"
    FlakyRelay.tried, FlakyRelay.sent, FlakyRelay.refusals = 0, [], 2
    _in_a_request(lambda: mailout.send_mail("Subject", "body", None, ["frodo@example.com"]))
    assert mailout.wait_until_sent(5)
    assert FlakyRelay.tried == 3 and len(FlakyRelay.sent) == 1
    assert mailout.failures() == []


@pytest.mark.django_db(transaction=True)
def test_a_mail_that_fails_for_good_is_counted_on_the_admins_front_page(settings, client):
    from django.core.cache import cache

    from tests.test_hardening import staff_browser

    cache.delete(mailout.FAILURES_KEY)
    settings.EMAIL_BACKEND = "tests.test_pass4_verify.FlakyRelay"
    FlakyRelay.tried, FlakyRelay.sent, FlakyRelay.refusals = 0, [], 99
    settings.ADMINS = []
    _in_a_request(lambda: mailout.send_mail("[PC Account] Verify Your Email Address", "body", None, ["frodo@example.com"]))
    assert mailout.wait_until_sent(5)
    assert FlakyRelay.tried == 1 + len(settings.MAIL_RETRY_PAUSES)
    [(when, subject)] = mailout.failures()
    assert subject == "[PC Account] Verify Your Email Address"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    page = staff_browser().get("/admin/").content.decode()
    assert "1 email could not be sent" in page and "Verify Your Email Address" in page


def test_a_persons_own_mail_goes_before_mail_strangers_caused(settings):
    settings.EMAIL_BACKEND = SLOW
    SlowRelay.SECONDS = 0.02
    try:
        mailout._start()
        blocker = threading.Event()
        real = mailout._deliver
        mailout._deliver = lambda item: (blocker.wait(5), real(item))
        try:
            for n in range(5):
                mailout._hand_over((mailout.STRANGERS, next(mailout._order), (mailout.get_connection(), _message(f"junk{n}@example.net"), False, 0)))
            mailout._hand_over((mailout.OWN, next(mailout._order), (mailout.get_connection(), _message("honest@example.org"), False, 0)))
        finally:
            blocker.set()
            mailout._deliver = real
        assert mailout.wait_until_sent(5)
    finally:
        SlowRelay.SECONDS = 0.3
    order = [m.to[0] for m in SlowRelay.sent[-6:]]
    assert order.index("honest@example.org") <= 1, order  # at most the one already being sent went first


def _message(to):
    from django.core.mail import EmailMessage

    return EmailMessage("Subject", "body", None, [to])
