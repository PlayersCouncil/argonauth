"""A browser that is already signed in is asked whose sign-in this is before an app is
signed in as it: "Sign in to Gemp as Frodo?", Proceed or Use A Different Account (Ketura,
2026-12-18; oidc/views.py, _whose_sign_in). A PC account session lasts six months and a
machine may have more than one person at it: coming straight back as whoever was signed in
last was too easy not to notice."""
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core import mail
from django.test import Client as Browser

from allauth.idp.oidc.models import Token

from oidc import views

from .helpers import (
    PASSWORD, answer_whose_sign_in, asked_whose_sign_in, authorize, code_from, make_client, make_user, proceed, redeem,
    sign_up, userinfo,
)

pytestmark = pytest.mark.django_db
LONG_AGO = 3 * 86400


def age_the_sign_in(browser, seconds=LONG_AGO):
    """Move every record of when this session signed in back by `seconds`."""
    session = browser.session
    for record in session.get("account_authentication_methods") or []:
        record["at"] -= seconds
    if "argonauth_signed_in_at" in session:
        stamp = session["argonauth_signed_in_at"]
        session["argonauth_signed_in_at"] = {**stamp, "at": stamp["at"] - seconds}
    session.save()


def signed_in(username="frodo", display_name="Frodo Baggins", ago=LONG_AGO):
    """A browser that signed in at this site, with the password, `ago` seconds back."""
    user = make_user(username=username, display_name=display_name)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": username, "password": PASSWORD}).status_code == 302
    if ago:
        age_the_sign_in(browser, ago)
    return browser, user


def who_is(tokens):
    return userinfo(tokens.json()["access_token"]).json()["preferred_username"]


def text_of(page):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", page.content.decode()))


# --- Who is asked ----------------------------------------------------------------------------

def test_a_browser_already_signed_in_is_shown_the_app_and_the_account_and_no_code_is_issued():
    make_client()
    browser, _ = signed_in()
    page, _ = authorize(browser)
    assert page.status_code == 200 and asked_whose_sign_in(page)
    html = page.content.decode()
    assert '<strong translate="no">Gemp</strong>' in html and '<strong translate="no">Frodo Baggins</strong>' in html
    assert "Sign in to Gemp as Frodo Baggins?" in text_of(page)
    assert "(frodo)" not in html  # the display name alone (Ketura, 2026-12-18)
    assert 'class="notice"' not in html  # and no note under the buttons
    assert re.findall(r'name="argonauth_answer"\s+value="([^"]+)"', html) == ["proceed", "different-account"]
    assert ">Proceed<" in re.sub(r">\s+", ">", re.sub(r"\s+<", "<", html))
    assert "Use A Different Account" in html
    assert page["Cache-Control"] == "no-store"
    assert not Token.objects.exists()
    assert "_auth_user_id" in browser.session  # and nothing has happened to the session


def test_an_account_with_no_display_name_is_named_by_its_username():
    make_client()
    browser, user = signed_in(username="pippin", display_name="Peregrin")
    assert "Sign in to Gemp as Peregrin?" in text_of(authorize(browser)[0])
    type(user).objects.filter(pk=user.pk).update(display_name="")
    assert "Sign in to Gemp as pippin?" in text_of(authorize(browser)[0])


def test_proceed_signs_the_app_in_as_that_account_and_is_good_for_that_one_trip():
    make_client()
    browser, _ = signed_in()
    page, verifier = authorize(browser)
    pressed = answer_whose_sign_in(browser, page)
    assert pressed.status_code == 302
    request = pressed["Location"]
    assert request.startswith("/identity/o/authorize?") and "argonauth_answer" not in request
    assert not Token.objects.exists()  # the press itself signs nobody in: the request is judged again
    assert who_is(redeem(Browser(), code_from(browser.get(request)), verifier)) == "frodo"
    # The same address again, and the app's next request, are asked again
    assert asked_whose_sign_in(browser.get(request))
    assert asked_whose_sign_in(authorize(browser)[0])


def test_use_a_different_account_signs_this_one_out_and_whoever_signs_in_goes_on_unasked():
    make_client()
    browser, _ = signed_in()
    make_user(username="sam", display_name="Samwise")
    page, verifier = authorize(browser)
    answer = answer_whose_sign_in(browser, page, "different-account")
    assert "_auth_user_id" not in browser.session
    assert answer.status_code == 302 and answer["Location"].startswith("/accounts/login/?next=")
    request = parse_qs(urlsplit(answer["Location"]).query)["next"][0]
    assert request.startswith("/identity/o/authorize?") and "state=st4te" in request
    # The sign-in page is on the way to the same app
    assert "Gemp" in text_of(browser.get(answer["Location"]))
    assert browser.post(answer["Location"], {"login": "sam", "password": PASSWORD})["Location"] == request
    assert who_is(redeem(Browser(), code_from(browser.get(request)), verifier)) == "sam"


def test_the_same_person_may_sign_in_again_after_use_a_different_account():
    make_client()
    browser, _ = signed_in()
    page, verifier = authorize(browser)
    answer = answer_whose_sign_in(browser, page, "different-account")
    request = browser.post(answer["Location"], {"login": "frodo", "password": PASSWORD})["Location"]
    assert who_is(redeem(Browser(), code_from(browser.get(request)), verifier)) == "frodo"


# --- Who is not asked ------------------------------------------------------------------------

def test_someone_who_signs_in_on_the_way_is_not_asked_and_their_next_trip_is():
    make_client()
    make_user()
    browser = Browser()
    to_sign_in, verifier = authorize(browser)
    back = browser.post(to_sign_in["Location"], {"login": "frodo", "password": PASSWORD})["Location"]
    assert who_is(redeem(Browser(), code_from(browser.get(back)), verifier)) == "frodo"
    # That sign-in carried one trip. The same app again, or another, asks
    make_client(client_id="redbook", system="", visible={"gemp": "primary"}, redirect="https://redbook.example/callback")
    assert asked_whose_sign_in(authorize(browser)[0])
    assert asked_whose_sign_in(authorize(browser, client_id="redbook", redirect="https://redbook.example/callback")[0])


def test_someone_who_registers_on_the_way_is_not_asked():
    make_client()
    browser = Browser()
    to_sign_in, verifier = authorize(browser)
    request = parse_qs(urlsplit(to_sign_in["Location"]).query)["next"][0]
    assert sign_up(browser, username="pippin", email="pippin@example.com", next=request).status_code == 302
    code = re.search(r"^\s{4}(\d{6})$", mail.outbox[-1].body, re.M).group(1)
    assert browser.post("/accounts/confirm-email/code/", {"code": code})["Location"] == request
    assert who_is(redeem(Browser(), code_from(browser.get(request)), verifier)) == "pippin"


def test_a_sign_in_carries_its_browser_into_one_app_for_two_minutes_and_no_longer():
    assert views.CARRIED_FOR == 120
    make_client()
    browser, _ = signed_in(ago=views.CARRIED_FOR - 30)  # signed in here, then found the way to the app
    code_from(authorize(browser)[0])
    late, _ = signed_in(username="sam", display_name="Samwise", ago=views.CARRIED_FOR + 30)
    assert asked_whose_sign_in(authorize(late)[0])


def test_a_page_request_still_in_flight_cannot_give_the_sign_in_a_second_trip():
    """Every request saves the whole session as it read it. A request of the page before
    (a status check, a form) that finishes after the app's request came through must not
    undo "this sign-in has made its trip": it is not kept in the session."""
    make_client()
    browser, _ = signed_in(ago=0)
    as_read_earlier = browser.session
    assert "_auth_user_id" in as_read_earlier
    code_from(authorize(browser)[0])
    as_read_earlier["something"] = "written late"
    as_read_earlier.save()
    assert asked_whose_sign_in(authorize(browser)[0])


def test_prompt_none_shows_nothing_to_someone_signed_in_long_ago():
    make_client()
    browser, _ = signed_in()
    response, verifier = authorize(browser, prompt="none")
    assert who_is(redeem(Browser(), code_from(response), verifier)) == "frodo"
    # ...and uses nothing up: an ordinary request is still asked
    assert asked_whose_sign_in(authorize(browser)[0])


def test_someone_who_has_just_entered_their_password_again_for_the_app_is_not_asked():
    make_client()
    browser, _ = signed_in()
    response, verifier = authorize(browser, prompt="login")
    stamped = response["Location"]
    to_password = browser.get(stamped)["Location"]
    assert to_password.startswith("/accounts/reauthenticate/")
    assert browser.post(to_password, {"password": PASSWORD})["Location"] == stamped
    code_from(browser.get(stamped))


def test_an_old_sign_in_asked_for_prompt_login_is_asked_for_the_password_and_not_whose_as_well():
    """One question, not two: the password page comes first, and answers both."""
    make_client()
    browser, _ = signed_in()
    response, _ = authorize(browser, prompt="login")
    assert response.status_code == 302 and not asked_whose_sign_in(browser.get(response["Location"]))


def test_a_session_that_cannot_say_when_it_signed_in_is_asked():
    make_client()
    browser, _ = signed_in(ago=0)
    session = browser.session
    for key in ("account_authentication_methods", "argonauth_signed_in_at"):
        session.pop(key, None)
    session.save()
    assert asked_whose_sign_in(authorize(browser)[0])


def test_someone_signed_out_is_sent_to_sign_in_as_ever():
    make_client()
    response, _ = authorize(Browser())
    assert response.status_code == 302 and response["Location"].startswith("/accounts/login/?next=")


# --- The answer is this browser's, about this request and this account -------------------------

def test_proceed_for_one_request_does_not_answer_another():
    make_client()
    browser, _ = signed_in()
    first, _ = authorize(browser)
    assert answer_whose_sign_in(browser, first).status_code == 302
    other, _ = authorize(browser, state="another")
    assert asked_whose_sign_in(other)


def test_proceed_pressed_in_one_browser_does_nothing_in_another():
    make_client()
    browser, user = signed_in()
    elsewhere = Browser()
    assert elsewhere.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).status_code == 302
    age_the_sign_in(elsewhere)
    page, _ = authorize(browser)
    request = answer_whose_sign_in(browser, page)["Location"]
    assert asked_whose_sign_in(elsewhere.get(request))


def test_an_answer_about_an_account_no_longer_signed_in_here_is_no_answer():
    """The page named Frodo; since then this browser was signed out, or in as someone else
    (another tab). Nobody is signed in or out by the stale page's buttons."""
    make_client()
    browser, _ = signed_in()
    sam = make_user(username="sam", display_name="Samwise")
    page, _ = authorize(browser)
    browser.force_login(sam)
    age_the_sign_in(browser)
    for answer in ("proceed", "different-account"):
        html = page.content.decode()
        action = re.search(r'<form method="post"\s+action="([^"]+)"', html).group(1).replace("&amp;", "&")
        account = re.search(r'name="argonauth_account" value="([^"]+)"', html).group(1)
        pressed = browser.post(action, {"argonauth_answer": answer, "argonauth_account": account})
        assert pressed.status_code == 302 and pressed["Location"].startswith("/identity/o/authorize?")
        assert browser.session["_auth_user_id"] == str(sam.pk)
        again = browser.get(pressed["Location"])
        assert asked_whose_sign_in(again) and '<strong translate="no">Samwise</strong>' in again.content.decode()
    browser.logout()
    pressed = browser.post(action, {"argonauth_answer": "proceed", "argonauth_account": account})
    assert browser.get(pressed["Location"])["Location"].startswith("/accounts/login/?next=")


def test_an_answer_that_is_neither_button_changes_nothing():
    make_client()
    browser, _ = signed_in()
    page, _ = authorize(browser)
    pressed = answer_whose_sign_in(browser, page, "something-else")
    assert pressed.status_code == 302 and "_auth_user_id" in browser.session
    assert asked_whose_sign_in(browser.get(pressed["Location"]))


def test_the_buttons_need_this_sites_own_form():
    """Another site cannot press Use A Different Account (signing its visitor out here) or
    Proceed for them: the answer is refused without the page's own token."""
    make_client()
    browser, user = signed_in()
    page, _ = authorize(browser)
    html = page.content.decode()
    assert 'name="csrfmiddlewaretoken"' in html
    action = re.search(r'<form method="post"\s+action="([^"]+)"', html).group(1).replace("&amp;", "&")
    strict = Browser(enforce_csrf_checks=True)
    strict.cookies = browser.cookies
    for answer in ("proceed", "different-account"):
        refused = strict.post(action, {"argonauth_answer": answer, "argonauth_account": str(user.pk)})
        assert refused.status_code == 403
    assert "_auth_user_id" in browser.session
    assert asked_whose_sign_in(browser.get(action))


def test_a_broken_request_is_refused_before_anyone_is_asked_or_signed_out():
    make_client()
    browser, user = signed_in()
    page, _ = authorize(browser, redirect_uri="https://elsewhere.example/callback")
    assert page.status_code == 400 and not asked_whose_sign_in(page)
    answer = browser.post(
        "/identity/o/authorize?client_id=nobody&response_type=code",
        {"argonauth_answer": "different-account", "argonauth_account": str(user.pk)},
    )
    assert answer.status_code == 400 and "_auth_user_id" in browser.session


def test_the_page_is_in_the_entrance_layout_and_names_escape():
    make_client()
    browser, user = signed_in()
    user.display_name = "Frodo & <b>Co</b>"
    user.save(update_fields=["display_name"])
    html = authorize(browser)[0].content.decode()
    assert "<h1>Sign In</h1>" in html and 'class="gate"' in html and '<nav class="side"' not in html
    assert "<b>Co</b>" not in html and "Frodo &amp; &lt;b&gt;Co&lt;/b&gt;</strong>" in html
