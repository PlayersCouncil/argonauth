"""The Lows of the fifth audit pass, each held by a check here."""
import pytest
from django.test import Client as Browser
from django.utils import timezone

from accounts.models import AppNotice, KnownToSite, User
from modqueue.queue import harmless
from tests.helpers import PASSWORD, make_user
from tests.test_settings import PROD, load

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("sender", [
    "Accounts <accounts@example.org>\nBcc: someone@example.org", "<>", "accounts",
    "Accounts <accounts@example.org", "a@example.org, b@example.org",
])
def test_a_sender_that_is_not_one_address_stops_the_start(sender):
    """N5-L5-03: else the app starts and every mail it sends fails, the admins' own included."""
    refused = load({**PROD, "ARGONAUTH_EMAIL_FROM": sender})
    assert refused.returncode != 0 and "ARGONAUTH_EMAIL_FROM must be one address" in refused.stderr


@pytest.mark.parametrize("sender", ["Player's Council Accounts <accounts@example.org>", "accounts@example.org"])
def test_one_address_with_or_without_a_name_is_a_sender(sender):
    assert load({**PROD, "ARGONAUTH_EMAIL_FROM": sender}).returncode == 0


@pytest.mark.parametrize("mark", ["͏", "️", "᠋", "︀", "\U000e0100"])
def test_a_mark_that_domain_names_ignore_after_the_dot_does_not_keep_a_name_whole(mark):
    """N5-L3-02: IDNA maps these to nothing, so evil.<mark>example is evil.example to a browser."""
    assert "evil[.]example" in harmless(f"see evil.{mark}example now")


def test_accented_letters_stay_as_they_are():
    assert harmless("Frodó Bolsón") == "Frodó Bolsón"


def test_erasure_keeps_no_record_of_the_sites_the_person_used(settings):
    """N5-L6-03: once the `erased` calls are noted, which sites and when has no use left."""
    from accounts import erasure

    settings.NOTIFY_RECEIVERS = {"gemp": {"url": "https://gemp.example.org/notices", "secret": "x" * 40}}
    frodo = make_user()
    KnownToSite.objects.create(user=frodo, site="gemp", how=KnownToSite.SIGN_IN, last_sign_in=timezone.now())
    erasure.erase(User.objects.get(pk=frodo.pk))
    assert not KnownToSite.objects.filter(user_id=frodo.pk).exists()
    assert list(AppNotice.objects.values_list("app", "kind")) == [("gemp", "erased")]


def test_an_erased_a_site_never_took_is_sent_again_by_tell_again_and_kept_until_then(settings):
    """N5-L6-04: an erased person never signs in there again, which is how a site learns what
    it missed; and housekeeping keeps the given-up row, the only record of it."""
    from datetime import timedelta

    from django.core.management import call_command

    from accounts import notices

    settings.NOTIFY_RECEIVERS = {"gemp": {"url": "https://gemp.example.org/notices", "secret": "x" * 40}}
    long_ago = timezone.now() - timedelta(days=90)
    AppNotice.objects.create(app="gemp", sub="11111111-1111-1111-1111-111111111111", kind="erased", made=long_ago,
                             done=long_ago, outcome="given up: 503")
    AppNotice.objects.create(app="gemp", sub="22222222-2222-2222-2222-222222222222", kind="account", made=long_ago,
                             done=long_ago, outcome="given up: 503")
    call_command("housekeeping", stdout=__import__("io").StringIO())
    assert list(AppNotice.objects.values_list("kind", flat=True)) == ["erased"]
    assert notices.again_erased() == 1
    assert notices.again_erased() == 0  # one waiting already
    assert AppNotice.objects.filter(kind="erased", done__isnull=True).count() == 1


def test_forget_with_a_value_that_is_not_an_id_is_no_server_error():
    """N5-L1-02: "²" passes str.isdigit and int() refuses it."""
    frodo = make_user()
    me = Browser(raise_request_exception=False)
    me.force_login(frodo)
    for value in ("²", "1.0", "-1", "9" * 40):
        assert me.post("/accounts/sessions/forget/", {"browser": value}).status_code == 302, value


def test_the_admins_sign_out_is_the_sites_own():
    """N5-L3-04: /admin/logout/ was Django's page ("Thanks for spending some quality time")."""
    from tests.test_hardening import staff_browser

    admin = staff_browser()
    page = admin.post("/admin/logout/", follow=True).content.decode()
    assert "_auth_user_id" not in admin.session
    assert "quality time" not in page


def test_signing_out_leaves_no_session_behind_once_its_page_has_been_shown():
    """N5-L7-02: the Privacy page names the cookies that stay after sign-out; a session is not one."""
    from django.conf import settings

    make_user("frodo")
    browser = Browser()
    browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD})
    browser.post("/accounts/logout/", follow=True)
    browser.get("/privacy/")
    kept = {name for name, morsel in browser.cookies.items() if morsel.value and morsel["max-age"] != 0}
    assert settings.SESSION_COOKIE_NAME not in kept
