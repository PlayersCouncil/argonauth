"""The audit's wording findings (audit/findings/U.md): what a person reads, in plain words."""
import pytest
from django.core import mail
from django.test import Client as Browser

from .helpers import PASSWORD, make_user

pytestmark = pytest.mark.django_db


def signed_in(username="frodo"):
    user = make_user(username)
    browser = Browser()
    assert browser.post("/accounts/login/", {"login": username, "password": PASSWORD}).status_code == 302
    return browser, user


def unverified(username="frodo"):
    user = make_user(username)
    user.emailaddress_set.update(verified=False)
    return user


# --- U-16: signing in before verifying ------------------------------------------------------

def test_signing_in_before_verifying_says_why_and_that_the_link_went_again():
    unverified()
    browser = Browser()
    page = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert "You can&#x27;t sign in until your email address is confirmed, so we&#x27;ve sent you the link again." in page
    assert len(mail.outbox) == 1


def test_signing_in_again_within_the_minute_does_not_claim_a_fresh_link():
    unverified()
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True)
    page = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert len(mail.outbox) == 1
    assert "Follow the link in the email we sent you." in page and "sent you the link again" not in page


def test_registering_says_nothing_about_signing_in():
    from .helpers import sign_up

    browser = Browser()
    sign_up(browser)
    assert "You can&#x27;t sign in" not in browser.get("/accounts/confirm-email/").content.decode()


# --- U-19: an account an admin has switched off ---------------------------------------------

def test_a_switched_off_account_is_told_why_whom_to_write_to_and_the_way_back(settings):
    settings.CONTACT_EMAIL = "help@example.org"  # ARGONAUTH_CONTACT_EMAIL
    user = make_user()
    user.is_active = False
    user.save()
    page = Browser().post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert "This account has been switched off by a Council admin, so you can't sign in with it." in page
    assert 'href="mailto:help@example.org"' in page
    assert 'href="/accounts/login/"' in page and 'href="/accounts/signup/"' in page


# --- U-21: the password reset pages ----------------------------------------------------------

def test_the_reset_page_names_the_address_to_write_to_and_has_the_way_back(settings):
    settings.CONTACT_EMAIL = "help@example.org"
    page = Browser().get("/accounts/password/reset/").content.decode()
    assert "contact us" not in page
    assert 'Write to <a href="mailto:help@example.org" translate="no">help@example.org</a>' in page
    assert 'href="/accounts/signup/"' in page and 'href="/accounts/login/"' in page  # the tabs (U2-09)


def test_the_reset_sent_page_names_the_address_to_write_to():
    make_user()
    browser = Browser()
    page = browser.post("/accounts/password/reset/", {"email": "frodo@example.com"}, follow=True).content.decode()
    assert "Nothing after a few minutes? Write to" in page and "contact us" not in page
    # The Sign In tab is the way back; no second one under the page (U2-09)
    assert 'href="/accounts/login/"' in page and "Back To Sign In" not in page


def test_a_used_reset_link_says_so_in_plain_words():
    import re

    make_user()
    browser = Browser()
    browser.post("/accounts/password/reset/", {"email": "frodo@example.com"})
    link = re.search(r"https?://\S+/accounts/password/reset/key/\S+", mail.outbox[-1].body).group(0)
    form = browser.get(link, follow=True)
    browser.post(form.wsgi_request.path, {"password1": "a new and different one", "password2": "a new and different one"})
    page = Browser().get(link, follow=True).content.decode()
    assert "Bad Token" not in page
    assert "<h1>This Link Has Already Been Used Or Has Expired</h1>" in page
    assert 'href="/accounts/password/reset/">Send A New Link</a>' in page


# --- U-28: "Please reauthenticate to safeguard your account" ----------------------------------

def test_entering_the_password_again_is_asked_in_plain_words_with_the_side_list_kept():
    browser, _ = signed_in()
    page = browser.post("/accounts/email/", {"action_add": "", "email": "sam@example.com"}, follow=True).content.decode()
    assert "reauthenticate" not in page.lower().replace("/accounts/reauthenticate/", "")
    assert "<h1>Confirm It's You</h1>" in page
    assert "Enter your password again to continue." in page
    assert '<nav class="side"' in page


def test_an_account_without_a_password_is_told_the_code_is_how_to_set_one():
    user = make_user()
    user.set_unusable_password()
    user.save()
    browser = Browser()
    browser.force_login(user)
    page = browser.get("/accounts/password/change/", follow=True).content.decode()
    assert "Your account has no password yet. To set one, we first email you a code, to check it's you." in page
    assert ">Send The Code To<" in page and "Recipient" not in page
    assert "Email Me A Code" in page


def test_on_the_way_to_an_app_the_check_stays_in_the_entrance_layout():
    from .helpers import authorize, make_client

    from .test_audit_oidc import follow_to_reauthentication, signed_in_twenty_days_ago

    make_client()
    browser, _ = signed_in_twenty_days_ago()
    response, _ = authorize(browser, prompt="login")
    address, _ = follow_to_reauthentication(browser, response)
    page = browser.get(address).content.decode()
    assert "<h1>Confirm It's You</h1>" in page
    assert '<nav class="side"' not in page and 'class="gate"' in page


# --- U-31, U-32: Connected Logins ------------------------------------------------------------

def social_only_browser():
    import time

    from allauth.socialaccount.models import SocialAccount

    user = make_user()
    user.set_unusable_password()
    user.save()
    account = SocialAccount.objects.create(user=user, provider="dummy", uid="77")
    browser = Browser()
    browser.force_login(user)
    session = browser.session
    session["account_authentication_methods"] = [{"method": "socialaccount", "at": time.time(), "provider": "dummy", "uid": "77"}]
    session.save()
    return browser, account


def test_removing_the_only_way_in_says_it_was_refused_and_offers_a_password():
    browser, account = social_only_browser()
    page = browser.post("/accounts/3rdparty/", {"account": account.pk}, follow=True).content.decode()
    assert "You can&#x27;t remove your only way to sign in. Set a password first, then remove this login." in page
    assert 'href="/accounts/password/set/">Set A Password</a>' in page
    assert "no password set up" not in page
    assert type(account).objects.filter(pk=account.pk).exists()


def test_connected_logins_is_hyphenated_and_connecting_names_the_service():
    from .helpers import dummy_login

    browser, _ = signed_in()
    page = browser.get("/accounts/3rdparty/").content.decode()
    assert "<h2>Add Third-Party Login</h2>" in page and "Argonauth" not in page
    response = dummy_login(browser, 501, "whatever@example.com", process="connect")
    if "/accounts/reauthenticate/" in response.get("Location", ""):
        response = browser.post(response["Location"], {"password": PASSWORD})
    page = browser.get(response["Location"], follow=True).content.decode()
    assert "Dummy is connected. You can now use it to sign in." in page
    assert "The third-party account has been connected." not in page
    [notice] = [m for m in mail.outbox if "Connected" in m.subject]
    assert notice.subject == "[PC Account] Dummy Login Connected"
    assert "    Dummy was connected to it, and can now be used to sign in." in notice.body


# --- U-38: a broken sign-in link from an app --------------------------------------------------

def test_an_unknown_app_gets_plain_words_and_the_real_reason_under_details():
    from .helpers import authorize

    response, _ = authorize(Browser(), client_id="nobody")
    page = response.content.decode()
    assert response.status_code == 400
    assert "<h1>This Sign-In Link Doesn't Work</h1>" in page
    assert "This sign-in link is broken or out of date. Go back to the site you came from and try again." in page
    assert "<details>" in page and "No app is registered with this client_id." in page and "PKCE" not in page
    assert 'href="/accounts/login/">Back To Sign In</a>' in page


def test_a_foreign_redirect_address_is_named_as_the_reason_not_pkce():
    from .helpers import authorize, make_client

    make_client()
    response, _ = authorize(Browser(), redirect="https://elsewhere.example/cb", code_challenge=None)
    assert response.status_code == 400
    assert b"The redirect address is not one registered for this app." in response.content


def test_a_bad_sign_out_link_says_nothing_was_changed():
    from .helpers import make_client

    make_client()
    browser, _ = signed_in()
    page = browser.get("/identity/o/logout", {"client_id": "gemp", "post_logout_redirect_uri": "https://elsewhere.example/"})
    assert page.status_code == 400
    assert "This sign-out link is broken or out of date, so nothing was changed." in page.content.decode()
    assert 'href="/">Your Account</a>' in page.content.decode()


# --- U-42: error pages give a way forward -----------------------------------------------------

def test_a_member_at_the_admin_is_told_it_is_for_admins_not_that_a_form_expired():
    browser, _ = signed_in()
    response = browser.get("/moderation/")
    page = response.content.decode()
    assert response.status_code == 403
    assert "Your account doesn't have access to this page. Some pages are for Council admins only." in page
    assert "expired" not in page
    assert 'class="button" href="/">Your Account</a>' in page


def test_not_found_offers_sign_in_to_someone_signed_out_and_the_account_to_someone_signed_in():
    page = Browser().get("/no/such/page").content.decode()
    assert 'class="button" href="/accounts/login/">Back To Sign In</a>' in page
    browser, _ = signed_in()
    assert 'class="button" href="/">Your Account</a>' in browser.get("/no/such/page").content.decode()


def test_too_many_tries_says_how_long_and_has_a_way_on():
    from allauth.core.internal.ratelimit import respond_429
    from django.test import RequestFactory

    page = respond_429(RequestFactory().get("/")).content.decode()
    assert "Wait a minute, then try again." in page and "Back To Sign In" in page


# --- U-25: what became of a username request --------------------------------------------------

def decided(decision, note=""):
    from accounts import username_requests
    from modqueue import queue

    browser, user = signed_in()
    admin = make_user("gandalf", is_staff=True)
    item = username_requests.request_change(user, "Strider", "a better name")
    mail.outbox.clear()
    queue.decide(item, admin, decision, note)
    return browser, user


def test_the_approval_email_says_the_new_name_in_its_subject_and_the_page_keeps_the_record():
    browser, user = decided("approved", "fine by me")
    assert [m.subject for m in mail.outbox] == ["[PC Account] Your New Username Is Strider"]
    page = browser.get("/username/").content.decode()
    assert "an admin approved your last request: your username changed from" in page
    assert '<strong translate="no">frodo</strong> to <strong translate="no">Strider</strong>. The old name no longer signs in.' in page
    assert "The admin's note: fine by me" in page


def test_the_decline_email_says_so_in_its_subject_and_the_page_keeps_the_record():
    browser, user = decided("declined")
    assert [m.subject for m in mail.outbox] == ["[PC Account] Your Username Request Was Declined"]
    page = browser.get("/username/").content.decode()
    assert 'an admin declined your last request, to change your username to <strong translate="no">Strider</strong>.' in page
    assert "The admin" not in page.split("an admin declined", 1)[1].split("</div>", 1)[0]


def test_someone_who_never_asked_sees_only_the_form():
    browser, _ = signed_in()
    page = browser.get("/username/").content.decode()
    assert "last request" not in page


# --- U-27, U-41: the emails --------------------------------------------------------------------

FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0"


def add_address(browser, email):
    response = browser.post("/accounts/email/", {"action_add": "", "email": email})
    if "/accounts/reauthenticate/" in response.get("Location", ""):
        browser.post(response["Location"], {"password": PASSWORD})
        response = browser.post("/accounts/email/", {"action_add": "", "email": email})
    return response


def test_an_added_address_is_told_someone_asked_to_add_it_and_that_ignoring_is_safe():
    browser, _ = signed_in()
    mail.outbox.clear()
    add_address(browser, "sam@example.com")
    [sent] = mail.outbox
    assert sent.to == ["sam@example.com"] and sent.subject == "[PC Account] Please Confirm Your Email Address"
    assert "Someone asked to add this email address (sam@example.com) to their PC account, frodo." in sent.body
    assert "If it wasn't you, ignore this email. Nothing changes, and any PC account of your own is not affected." in sent.body
    assert "register an account" not in sent.body and "/accounts/confirm-email/" in sent.body


def test_a_new_account_is_asked_to_finish_setting_up():
    from .helpers import sign_up, verification_link

    sign_up(Browser())
    [sent] = mail.outbox
    assert "To finish setting up your PC account (Frodo), confirm your email address by opening this link:" in sent.body
    assert "Someone asked to add" not in sent.body
    assert verification_link()


def test_a_security_notice_says_what_to_do_names_the_browser_and_gives_the_time_zone(settings):
    settings.CONTACT_EMAIL = "help@example.org"
    browser, _ = signed_in()
    mail.outbox.clear()
    new = "another long passphrase"
    browser.post(
        "/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new}, HTTP_USER_AGENT=FIREFOX
    )
    [sent] = mail.outbox
    assert sent.subject == "[PC Account] Password Changed"
    assert sent.body.startswith("A change was made to your PC account (frodo):\n\n    Its password was changed.")
    assert "If this wasn't you, reset your password straight away, and write to help@example.org to tell us:" in sent.body
    assert "/accounts/password/reset/\n" in sent.body
    assert "- Browser: Firefox on Windows\n" in sent.body
    assert " UTC\n" in sent.body
    assert "proper security precautions" not in sent.body and "Gecko" not in sent.body


def test_the_reset_and_already_registered_emails_are_in_plain_words():
    from .helpers import sign_up

    make_user()
    Browser().post("/accounts/password/reset/", {"email": "frodo@example.com"})
    sign_up(Browser(), username="Frodo2", email="frodo@example.com")
    reset, exists = mail.outbox
    assert reset.subject == "[PC Account] Reset Your Password"
    assert "To choose a new password, open this link:" in reset.body
    assert exists.subject == "[PC Account] Account Already Exists"
    assert "signup" not in exists.body and "password forgotten procedure" not in exists.body
    assert "There is already an account with this address, so no new one was made." in exists.body


@pytest.mark.parametrize(
    "claimed, words",
    [
        (FIREFOX, "Firefox on Windows"),
        ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1", "Safari on iPhone"),
        ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0", "Edge on Windows"),
        ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36", "Chrome on Android"),
        ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15", "Safari on Mac"),
        ("curl/8.5.0", "an unknown browser"),
        ("", "an unknown browser"),
    ],
)
def test_browsers_are_named_as_people_know_them(claimed, words):
    from accounts.useragent import describe

    assert describe(claimed) == words


# --- U-23: signed out from elsewhere --------------------------------------------------------------

SIGNED_OUT_ELSEWHERE = (
    "You were signed out, because your password was changed or this browser was signed out from another one. "
    "Sign in again to carry on."
)


def two_browsers():
    make_user()
    first, second = Browser(), Browser()
    for browser in (first, second):
        assert browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}).status_code == 302
        browser.get("/")  # reads the "signed in" message
    return first, second


def test_a_browser_signed_out_by_a_password_change_elsewhere_is_told_why_once():
    first, second = two_browsers()
    new = "another long passphrase"
    first.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new})
    page = second.get("/", follow=True).content.decode()
    assert SIGNED_OUT_ELSEWHERE in page
    assert SIGNED_OUT_ELSEWHERE not in second.get("/accounts/login/").content.decode()
    # The browser that changed it is still signed in, and is told nothing of the sort
    assert SIGNED_OUT_ELSEWHERE not in first.get("/").content.decode()


def test_a_form_sent_after_being_signed_out_elsewhere_is_explained_on_the_sign_in_page():
    first, second = two_browsers()
    new = "another long passphrase"
    first.post("/accounts/password/change/", {"oldpassword": PASSWORD, "password1": new, "password2": new})
    page = second.post("/", {"display_name": "Mr Underhill", "language": "en"}, follow=True)
    assert page.wsgi_request.path == "/accounts/login/"
    assert SIGNED_OUT_ELSEWHERE in page.content.decode()


def test_signing_out_here_says_nothing_of_the_sort():
    browser, _ = signed_in()
    browser.get("/")
    browser.post("/accounts/logout/")
    assert SIGNED_OUT_ELSEWHERE not in browser.get("/", follow=True).content.decode()


def test_the_cookie_says_nothing_but_signed_in():
    from django.conf import settings

    browser, _ = signed_in()
    cookie = browser.get("/").cookies[settings.SIGNED_IN_COOKIE_NAME]
    assert cookie.value == "1" and cookie["httponly"] and cookie["samesite"] == "Lax"
    assert int(cookie["max-age"]) == settings.SESSION_COOKIE_AGE
