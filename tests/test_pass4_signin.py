"""Fourth audit pass, sign-in: the network's counts do not refuse an account's own browser
(Decision 10's addition, W-07) and say which count it was; a recognised browser is
recognised at one name only (W-08); recognised browsers on the Sessions page, forgotten
there or at sign-out (Decision 13); the staff session length on the way in (W-12); Change
Password's wait, boxes and words (U4-03, U4-05, U4-07, M4-05); `manage.py changepassword`."""
import io
import re
import time
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.hashers import MD5PasswordHasher
from django.core.management import call_command
from django.test import Client as Browser
from django.utils import timezone

from accounts.models import AccountEvent, RecognisedBrowser
from tests.helpers import PASSWORD, dummy_login, make_user

pytestmark = pytest.mark.django_db
WRONG = "not the password at all"
NEW = "a brand new pass phrase"
HOME, ELSEWHERE = "198.51.100.1", "203.0.113.9"
COOKIE = django_settings.RECOGNISED_COOKIE_NAME
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0"
DAY = 86400


@contextmanager
def later(seconds):
    """Both clocks `seconds` ahead: the waits' (timezone.now) and allauth's own limits' (time.time)."""
    now = timezone.now() + timedelta(seconds=seconds)
    with mock.patch.object(timezone, "now", return_value=now), mock.patch("time.time", return_value=now.timestamp()):
        yield


HASHED = []


class CountingHasher(MD5PasswordHasher):
    """Every slow hash, a real check or the stand-in for a name nobody has, is one encode."""

    def encode(self, password, salt):
        HASHED.append(1)
        return super().encode(password, salt)


class NewerHasher(MD5PasswordHasher):
    algorithm = "md5-newer"


@contextmanager
def counting_hashes():
    from django.test import override_settings

    with override_settings(PASSWORD_HASHERS=["tests.test_pass4_signin.CountingHasher"]):
        HASHED.clear()
        yield HASHED


def answer(response):
    """"in", "wrong", ("wrong passwords", N) / ("sign-ins", N) for the network's two counts,
    or N for the name's wait."""
    if response.status_code == 302:
        return "in"
    text = response.content.decode()
    told = re.search(r"Too many (wrong passwords|sign-ins) have come from your network\. Try again in (\d+) seconds?", text)
    if told:
        return (told.group(1), int(told.group(2)))
    told = re.search(r"Too many wrong passwords\. Try again in (\d+) seconds?", text)
    return int(told.group(1)) if told else "wrong"


def guess(login, ip=HOME, password=WRONG, browser=None):
    browser = browser or Browser(REMOTE_ADDR=ip)
    return answer(browser.post("/accounts/login/", {"login": login, "password": password}))


def recognised_browser(user, ip=HOME, login=None, agent=FIREFOX):
    """A browser that has signed in to `user` (typing `login`, the username by default) and
    signed out: it keeps its cookie."""
    browser = Browser(REMOTE_ADDR=ip, HTTP_USER_AGENT=agent)
    assert guess(login or user.username, password=PASSWORD, browser=browser) == "in"
    browser.post("/accounts/logout/")
    assert "_auth_user_id" not in browser.session and browser.cookies[COOKIE].value
    return browser


def spend_the_network(ip=HOME, right=False):
    """Ten password checks from `ip` by other people: wrong ones at names nobody has, or
    right ones by ten other members."""
    if right:
        people = [make_user(f"neighbour{n}") for n in range(10)]
        assert [guess(p.username, ip=ip, password=PASSWORD) for p in people] == ["in"] * 10
    else:
        assert [guess(f"made-up-{n}", ip=ip) for n in range(10)] == ["wrong"] * 10


def hold_from_everywhere(name, settings):
    """The name's ceiling from everywhere passed: a fresh browser is held for a minute."""
    settings.PASSWORD_WRONG_ANYWHERE = (6, 3600)
    for n in range(3):
        for _ in range(3):
            guess(name, ip=f"10.9.{n}.1")
    assert guess(name, ip="10.9.200.1", password=PASSWORD) == 60


def tokens(user):
    return RecognisedBrowser.objects.filter(user=user).count()


# --- W-07: Decision 10's addition -------------------------------------------------------------

def test_a_recognised_browser_signs_in_when_strangers_have_spent_its_networks_count():
    """Decision 10's addition: with the address's ten spent by someone else's wrong passwords,
    the owner's recognised browser signs in with the right password; a fresh browser there
    is still refused, and says why."""
    frodo = make_user()
    mine = recognised_browser(frodo, ip="192.0.2.60")
    mine.defaults["REMOTE_ADDR"] = HOME
    with later(0):
        spend_the_network()
        assert guess("frodo", password=PASSWORD) == ("wrong passwords", 60)
        assert guess("frodo", browser=mine, password=PASSWORD) == "in"


def test_ten_right_sign_ins_are_not_called_wrong_passwords_and_the_wait_counts_down():
    """W-07: password checks of any kind count (ten a minute per address, decided); the
    eleventh is told the true thing, with the countdown and what it says at 0."""
    make_user("eleventh")
    with later(0):
        spend_the_network(right=True)
        page = Browser(REMOTE_ADDR=HOME).post("/accounts/login/", {"login": "eleventh", "password": PASSWORD})
    text = page.content.decode()
    assert answer(page) == ("sign-ins", 60) and "wrong passwords" not in text
    button = re.search(r'<button type="submit"[^>]*>', text.split("<main", 1)[1]).group(0)
    assert 'data-countdown="60"' in button and "60 seconds" in button
    assert "You can try again now." in button


def test_a_recognised_browser_is_spared_right_sign_ins_too():
    frodo = make_user()
    mine = recognised_browser(frodo, ip="192.0.2.61")
    mine.defaults["REMOTE_ADDR"] = HOME
    with later(0):
        spend_the_network(right=True)
        assert guess("frodo", browser=mine, password=PASSWORD) == "in"


def test_a_signed_in_session_is_spared_the_network_at_both_pages_up_to_a_ceiling_of_its_own(settings):
    """Decision 16: Confirm It's You and Change Password alike are not refused by the
    network's counts, and share thirty checks a minute per address of their own (fifth
    pass N5-L1-01). Past it: refused unhashed, worded for someone signed in."""
    assert settings.SIGNED_IN_PASSWORD_CHECKS_PER_ADDRESS == (30 * settings.RATE_LIMIT_SCALE, 60)
    frodo = make_user()
    me = Browser(REMOTE_ADDR=HOME)
    me.force_login(frodo)
    with later(0):
        spend_the_network()
        assert me.post("/accounts/reauthenticate/?next=/accounts/email/", {"password": PASSWORD}).status_code == 302
        page = me.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": NEW, "password2": NEW})
        assert page.status_code == 302
    settings.SIGNED_IN_PASSWORD_CHECKS_PER_ADDRESS = (1, 60)
    sam = make_user("sam")
    other = Browser(REMOTE_ADDR=HOME)
    other.force_login(sam)
    with later(0):
        assert other.post("/accounts/reauthenticate/?next=/accounts/email/", {"password": PASSWORD}).status_code == 302
        refused = other.post("/accounts/reauthenticate/?next=/accounts/email/", {"password": PASSWORD})
        assert refused.status_code == 200
        assert "Too many passwords have been checked from your network" in refused.content.decode()


def test_the_spared_still_meet_their_own_wait():
    """A recognised browser's wrong passwords, with the network spent: three, then its own wait."""
    frodo = make_user()
    mine = recognised_browser(frodo, ip="192.0.2.62")
    mine.defaults["REMOTE_ADDR"] = HOME
    with later(0):
        spend_the_network()
        with counting_hashes() as hashed:
            assert [guess("frodo", browser=mine) for _ in range(5)] == ["wrong"] * 3 + [1, 1]
        assert len(hashed) == 3


def test_with_the_network_spent_a_stranger_reads_the_same_for_a_name_that_exists_and_one_that_does_not():
    make_user()
    with later(0):
        spend_the_network()
        pages = {name: Browser(REMOTE_ADDR=HOME).post("/accounts/login/", {"login": name, "password": PASSWORD}) for name in ("frodo", "nobody_at_all")}
    texts = {name: re.sub(r'value="[^"]{20,}"', "", page.content.decode()).replace(name, "NAME") for name, page in pages.items()}
    assert texts["frodo"] == texts["nobody_at_all"] and pages["frodo"].status_code == 200


# --- W-08: a token is recognised at the one name it was typed with ---------------------------

@pytest.mark.parametrize("spent", ["wait", "network", "ceiling"])
def test_a_token_does_not_tell_its_holder_whether_another_name_is_its_accounts(spent, settings):
    """W-08: the holder of a cookie left on a shared computer knows the name the browser
    offers (here the username). Whether a candidate address is the account's or nobody's,
    once the token's own wait has started, the network's count is spent, or the candidate is
    held from everywhere, the answer and the number of hashes are the same."""
    frodo = make_user()
    make_user("sam")
    token = recognised_browser(frodo, ip="192.0.2.10").cookies[COOKIE].value
    seen = {}
    for n, candidate in enumerate(("frodo@example.com", "sam-other@example.com")):
        ip = f"10.6.0.{n + 1}"
        b = Browser(REMOTE_ADDR=ip)
        b.cookies[COOKIE] = token
        with later(3600 * (n + 1)):
            if spent == "wait":
                for _ in range(3):
                    guess("frodo", browser=b)
            elif spent == "network":
                spend_the_network(ip=ip)
            else:
                hold_from_everywhere(candidate, settings)
            with counting_hashes() as hashed:
                seen[candidate] = (guess(candidate, browser=b, password=PASSWORD + "?"), len(hashed))
    assert seen["frodo@example.com"] == seen["sam-other@example.com"], seen


def test_a_browser_is_recognised_at_the_name_its_sign_in_was_typed_with(settings):
    """Signed in by address: recognised at the address and not the username; the next sign-in
    there, by username, moves it to the username."""
    frodo = make_user()
    mine = recognised_browser(frodo, login="Frodo@Example.com ")
    hold_from_everywhere("frodo@example.com", settings)
    hold_from_everywhere("frodo", settings)
    assert guess("frodo@example.com", browser=mine, password=PASSWORD) == "in"
    mine.post("/accounts/logout/")
    assert guess("frodo", browser=mine, password=PASSWORD) == 60
    settings.PASSWORD_WRONG_ANYWHERE = (100, 3600)
    with later(3601):
        assert guess("frodo", browser=mine, password=PASSWORD) == "in"
        mine.post("/accounts/logout/")
        hold_from_everywhere("frodo", settings)
        assert guess("frodo", browser=mine, password=PASSWORD) == "in"


def test_a_provider_sign_in_is_recognised_at_the_username(settings):
    b = Browser()
    assert dummy_login(b, 41, "gandalf@example.com").status_code == 302
    b.post("/accounts/3rdparty/signup/", {"username": "gandalf", "display_name": "Gandalf"})
    from accounts.models import User

    gandalf = User.objects.get(username="gandalf")
    gandalf.set_password(PASSWORD)
    User.objects.filter(pk=gandalf.pk).update(password=gandalf.password)  # (not through save, which would forget)
    b.post("/accounts/logout/")
    hold_from_everywhere("gandalf", settings)
    assert guess("gandalf", browser=b, password=PASSWORD) == "in"


def test_a_token_made_before_names_were_kept_is_recognised_nowhere(settings):
    frodo = make_user()
    mine = recognised_browser(frodo)
    RecognisedBrowser.objects.update(name_digest="")
    hold_from_everywhere("frodo", settings)
    assert guess("frodo", browser=mine, password=PASSWORD) == 60


# --- Decision 13: the Sessions page ------------------------------------------------------------

def sessions_page(browser):
    page = browser.get("/accounts/sessions/")
    assert page.status_code == 200
    return page.content.decode()


def recognised_rows(text):
    part = text.split('id="recognised"', 1)[1]
    body = re.search(r"<tbody>(.*?)</tbody>", part, re.S)
    return re.findall(r"<tr>(.*?)</tr>", body.group(1), re.S) if body else []


def test_the_sessions_page_lists_the_accounts_recognised_browsers_and_marks_this_one():
    frodo = make_user()
    with later(-3 * DAY):
        recognised_browser(frodo, ip="192.0.2.1", agent=FIREFOX)
    mine = recognised_browser(frodo, ip="192.0.2.2", agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1")
    make_user("sam")
    recognised_browser(make_user("pippin"), ip="192.0.2.3")
    assert guess("frodo", browser=mine, password=PASSWORD) == "in"
    rows = recognised_rows(sessions_page(mine))
    assert len(rows) == 2
    assert "Safari on iPhone" in rows[0] and "This Browser" in rows[0]
    assert "Firefox on Windows" in rows[1] and "This Browser" not in rows[1] and "3\xa0days ago" in rows[1]
    assert all('name="browser"' in row for row in rows)


def test_a_browser_recognised_before_its_name_was_kept_reads_not_recorded():
    frodo = make_user()
    recognised_browser(frodo)
    RecognisedBrowser.objects.update(user_agent="")
    me = Browser()
    me.force_login(frodo)
    rows = recognised_rows(sessions_page(me))
    assert len(rows) == 1 and "Not recorded" in rows[0] and "unknown" not in rows[0]


def test_forget_one_removes_it_clears_this_browsers_cookie_and_is_logged(settings):
    frodo = make_user()
    other = recognised_browser(frodo, ip="192.0.2.5")
    mine = recognised_browser(frodo, ip="192.0.2.6")
    assert guess("frodo", browser=mine, password=PASSWORD) == "in"
    this = RecognisedBrowser.objects.get(digest__in=[r.digest for r in RecognisedBrowser.objects.all()], last_used=RecognisedBrowser.objects.order_by("-last_used").first().last_used)
    r = mine.post("/accounts/sessions/forget/", {"browser": this.pk})
    assert r.status_code == 302 and r.cookies[COOKIE].value == "" and tokens(frodo) == 1
    assert AccountEvent.objects.filter(user=frodo, kind="recognised_browser_forgotten", detail="Firefox on Windows").count() == 1
    # The other one is still recognised, and forgetting it leaves this browser's cookie alone (it has none now)
    left = RecognisedBrowser.objects.get(user=frodo)
    hold_from_everywhere("frodo", settings)
    assert guess("frodo", browser=other, password=PASSWORD) == "in"
    signed_in = Browser()
    signed_in.force_login(frodo)
    r = signed_in.post("/accounts/sessions/forget/", {"browser": left.pk})
    assert COOKIE not in r.cookies and tokens(frodo) == 0


def test_forget_all_forgets_every_one_of_the_accounts_and_no_one_elses():
    frodo = make_user()
    sam = make_user("sam")
    recognised_browser(sam, ip="192.0.2.9")
    recognised_browser(frodo, ip="192.0.2.7")
    mine = recognised_browser(frodo, ip="192.0.2.8")
    assert guess("frodo", browser=mine, password=PASSWORD) == "in"
    r = mine.post("/accounts/sessions/forget/", {"browser": "all"})
    assert r.status_code == 302 and r.cookies[COOKIE].value == ""
    assert tokens(frodo) == 0 and tokens(sam) == 1
    assert AccountEvent.objects.filter(user=frodo, kind="recognised_browsers_forgotten", detail="2").count() == 1
    assert "None." in sessions_page(mine).split('id="recognised"', 1)[1]


def test_nobody_can_see_or_forget_another_accounts_entry_by_its_id():
    frodo = make_user()
    sam = make_user("sam")
    recognised_browser(sam, ip="192.0.2.9")
    theirs = RecognisedBrowser.objects.get(user=sam)
    me = Browser()
    me.force_login(frodo)
    assert recognised_rows(sessions_page(me)) == []
    r = me.post("/accounts/sessions/forget/", {"browser": theirs.pk})
    assert r.status_code == 302 and tokens(sam) == 1
    me.post("/accounts/sessions/forget/", {"browser": "all"})
    assert tokens(sam) == 1 and not AccountEvent.objects.filter(user=sam, kind__startswith="recognised").exists()


def test_forget_is_a_post_with_csrf_and_needs_a_sign_in():
    frodo = make_user()
    recognised_browser(frodo)
    row = RecognisedBrowser.objects.get()
    strict = Browser(enforce_csrf_checks=True)
    strict.force_login(frodo)
    assert strict.post("/accounts/sessions/forget/", {"browser": row.pk}).status_code == 403
    assert strict.get("/accounts/sessions/forget/", {"browser": row.pk}).status_code == 405
    stranger = Browser()
    r = stranger.post("/accounts/sessions/forget/", {"browser": row.pk})
    assert r.status_code == 302 and "/accounts/login/" in r["Location"]
    assert tokens(frodo) == 1
    # ...and with a CSRF token, signed in, it works
    page = strict.get("/accounts/sessions/").content.decode()
    csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page).group(1)
    assert strict.post("/accounts/sessions/forget/", {"browser": row.pk, "csrfmiddlewaretoken": csrf}).status_code == 302
    assert tokens(frodo) == 0


# --- Decision 13: signing out ------------------------------------------------------------------

def test_signing_out_says_the_browser_is_still_recognised_and_its_button_forgets_only_this_one():
    frodo = make_user()
    elsewhere = recognised_browser(frodo, ip="192.0.2.20")
    b = Browser(REMOTE_ADDR=HOME)
    assert guess("frodo", browser=b, password=PASSWORD) == "in"
    page = b.post("/accounts/logout/", follow=True).content.decode()
    assert "This browser will still be recognised" in page and 'action="/accounts/forget-this-browser/"' in page
    assert re.search(r'<button type="submit"[^>]*>([^<]*)<', page.split("<main", 1)[1]).group(1).strip() == "Sign In"  # still the first button
    assert "This browser will still be recognised" not in b.get("/accounts/login/").content.decode()  # said once
    r = b.post("/accounts/forget-this-browser/")
    assert r.status_code == 302 and r.cookies[COOKIE].value == ""
    assert tokens(frodo) == 1 and RecognisedBrowser.objects.get().digest != ""
    assert AccountEvent.objects.filter(user=frodo, kind="recognised_browser_forgotten").count() == 1
    assert "no longer recognised" in b.get(r["Location"]).content.decode()
    # The other browser's token is untouched: it still gets in while the name is held
    from django.test import override_settings

    with override_settings(PASSWORD_WRONG_ANYWHERE=(6, 3600)):
        for n in range(3):
            for _ in range(3):
                guess("frodo", ip=f"10.9.{n}.1")
        assert guess("frodo", browser=elsewhere, password=PASSWORD) == "in"


def test_the_sign_out_line_is_not_shown_to_a_browser_that_is_not_recognised():
    frodo = make_user()
    b = Browser()
    b.force_login(frodo)  # signed in without a sign-in here: no cookie
    page = b.post("/accounts/logout/", follow=True).content.decode()
    assert "will still be recognised" not in page


def test_the_forget_this_browser_button_forgets_nothing_without_a_cookie_and_needs_csrf():
    frodo = make_user()
    recognised_browser(frodo)
    assert Browser().post("/accounts/forget-this-browser/").status_code == 302
    assert tokens(frodo) == 1
    assert Browser(enforce_csrf_checks=True).post("/accounts/forget-this-browser/").status_code == 403


# --- W-12: the staff length on the way in ------------------------------------------------------

def _signed_in_with_a_code(user):
    from tests.test_audit_limits import totp_for

    code = totp_for(user)
    b = Browser(REMOTE_ADDR="192.0.2.90")
    step = b.post("/accounts/login/", {"login": user.username, "password": PASSWORD})
    assert b.post(step["Location"], {"code": code()}).status_code == 302
    return b


def test_a_session_idle_longer_than_a_staff_session_is_over_once_its_account_is_made_staff():
    frodo = make_user()
    b = _signed_in_with_a_code(frodo)
    with later(31 * DAY):
        frodo.is_staff = frodo.is_superuser = True
        frodo.save()
        r = b.get("/admin/")
        assert r.status_code == 302 and "login" in r["Location"]
        assert "_auth_user_id" not in b.session


def test_a_session_used_within_the_staff_length_carries_on_when_made_staff():
    frodo = make_user()
    b = _signed_in_with_a_code(frodo)
    with later(29 * DAY):
        assert b.get("/").status_code == 200
        frodo.is_staff = frodo.is_superuser = True
        frodo.save()
    with later(29 * DAY + 3600):
        assert b.get("/admin/").status_code == 200


def test_a_members_session_idle_for_months_is_untouched():
    frodo = make_user()
    b = _signed_in_with_a_code(frodo)
    with later(150 * DAY):
        assert b.get("/").status_code == 200


# --- Change Password (U4-03, U4-05, U4-07, M4-05) ---------------------------------------------

def change(browser, old, new1=NEW, new2=None):
    return browser.post("/accounts/password/change/", {"oldpassword": old, "password1": new1, "password2": new2 or new1})


def box(text, name):
    return re.search(rf'<input[^>]*name="{name}"[^>]*>', text).group(0)


def test_change_password_follows_its_wait_and_never_shows_a_whole_page_too_many_tries():
    """U4-03, as the audit walked it: four wrong current passwords (the third and fourth start
    waits of 1 and 2 seconds), the right one pressed during the wait, then again once the
    wait says it is over: the wait answers every time, never allauth's whole-page 429."""
    frodo = make_user()
    me = Browser(REMOTE_ADDR=HOME)
    me.force_login(frodo)
    steps = [(0, WRONG), (0, WRONG), (0, WRONG), (1.01, WRONG), (1.5, PASSWORD), (3.1, PASSWORD)]
    pages = []
    for at, old in steps:
        with later(at):
            pages.append(change(me, old))
    assert [p.status_code for p in pages] == [200] * 5 + [302]
    assert "We haven&#x27;t checked that password" in pages[4].content.decode()


def test_a_wrong_current_password_keeps_the_new_ones():
    frodo = make_user()
    me = Browser()
    me.force_login(frodo)
    text = change(me, WRONG).content.decode()
    assert "That isn&#x27;t your current password." in text
    assert f'value="{NEW}"' in box(text, "password1") and f'value="{NEW}"' in box(text, "password2")
    assert "value=" not in box(text, "oldpassword")


def test_a_mismatch_keeps_the_first_new_one_and_never_the_current_password():
    """Decision 20: the current password is never written back into the page."""
    frodo = make_user()
    me = Browser()
    me.force_login(frodo)
    text = change(me, PASSWORD, NEW, NEW + "x").content.decode()
    assert "value=" not in box(text, "oldpassword") and f'value="{NEW}"' in box(text, "password1")
    assert "value=" not in box(text, "password2")


def test_a_new_password_that_is_not_allowed_is_emptied_with_its_repeat():
    frodo = make_user()
    me = Browser()
    me.force_login(frodo)
    text = change(me, PASSWORD, "short").content.decode()
    assert "value=" not in box(text, "oldpassword")
    assert "value=" not in box(text, "password1") and "value=" not in box(text, "password2")


def test_a_refused_current_password_is_not_kept_either_but_the_new_ones_are():
    """Decision 20, even when the refusal means it was not checked at all."""
    frodo = make_user()
    me = Browser()
    me.force_login(frodo)
    for _ in range(3):
        change(me, WRONG)
    text = change(me, PASSWORD).content.decode()
    assert "We haven&#x27;t checked that password" in text
    assert "value=" not in box(text, "oldpassword") and f'value="{NEW}"' in box(text, "password1")


def test_the_countdown_says_what_happens_at_zero_in_place_of_try_again_in_0_seconds():
    """U4-05: every password form's button carries what the sentence becomes at 0, for
    the shared countdown (static/argonauth.js)."""
    frodo = make_user()
    me = Browser()
    me.force_login(frodo)
    for _ in range(2):
        change(me, WRONG)
    text = change(me, WRONG).content.decode()
    button = re.search(r'<button type="submit"[^>]*>', text.split("<main", 1)[1]).group(0)
    assert 'data-countdown="1"' in button
    assert 'data-countdown-done="That isn&#x27;t your current password. You can try again now."' in button
    text = Browser(REMOTE_ADDR=HOME).post("/accounts/login/", {"login": "x", "password": WRONG}).content.decode()
    assert "data-countdown" not in text
    for _ in range(2):
        guess("frodo")
    text = Browser(REMOTE_ADDR=HOME).post("/accounts/login/", {"login": "frodo", "password": WRONG}).content.decode()
    assert "You can try again now." in re.search(r'<button type="submit"[^>]*>', text.split("<main", 1)[1]).group(0)


def test_the_shared_countdown_replaces_the_sentence_at_zero():
    script = (django_settings.BASE_DIR / "static" / "argonauth.js").read_text()
    assert "countdownDone" in script and 'item.textContent = button.dataset.countdownDone' in script


def test_change_password_says_the_other_browsers_were_signed_out():
    frodo = make_user()
    other = Browser()
    other.force_login(frodo)
    me = Browser()
    me.force_login(frodo)
    page = me.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": NEW, "password2": NEW}, follow=True)
    assert "Anywhere else you were signed in has been signed out." in page.content.decode()
    assert other.get("/").status_code == 302


# --- Info: Django's own changepassword ----------------------------------------------------------

def test_djangos_changepassword_command_forgets_recognised_browsers():
    frodo = make_user()
    sam = make_user("sam")
    recognised_browser(frodo)
    recognised_browser(sam, ip=ELSEWHERE)
    with mock.patch("getpass.getpass", return_value=NEW):
        call_command("changepassword", "frodo", stdout=io.StringIO())
    assert tokens(frodo) == 0 and tokens(sam) == 1


def test_a_hash_upgrade_at_sign_in_is_not_a_password_change(settings):
    """Django re-hashes a password at sign-in when the hasher changes; that keeps the browsers."""
    frodo = make_user()
    recognised_browser(frodo)
    settings.PASSWORD_HASHERS = ["tests.test_pass4_signin.NewerHasher", *settings.PASSWORD_HASHERS]
    assert guess("frodo", ip=ELSEWHERE, password=PASSWORD) == "in"
    frodo.refresh_from_db()
    assert frodo.password.startswith("md5-newer$") and tokens(frodo) == 2


def test_a_sign_in_waiting_at_its_second_step_ends_with_the_persons_own_password_change():
    """Fifth pass N5-L3-03: begun with the old password, it cannot be finished with a code
    after the person has changed or reset the password."""
    from allauth.mfa.totp.internal import auth as totp

    frodo = make_user()
    secret = totp.generate_totp_secret()
    totp.TOTP.activate(frodo, secret)
    waiting = Browser()
    where = waiting.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})["Location"]
    assert "/2fa/authenticate" in where
    owner = Browser()
    owner.force_login(frodo)
    owner.post("/accounts/reauthenticate/", {"password": PASSWORD})
    owner.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": NEW, "password2": NEW})
    frodo.refresh_from_db()
    assert frodo.check_password(NEW)
    code = totp.format_hotp_value(totp.hotp_value(secret, next(totp.yield_hotp_counters_from_time())))
    waiting.post(where, {"code": code})
    assert "_auth_user_id" not in waiting.session
    # The owner's own session is the one that made the change: it stays
    assert owner.session.get("_auth_user_id") == str(frodo.pk)
