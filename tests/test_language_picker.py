"""The language picker in the header of every page (templates/_topbar.html,
views.choose_language): a globe and two letters; opened, every language named in itself.
For a visitor it sets this browser's language; for someone signed in it changes the
account's, exactly as the profile's Language field does."""
import re

import pytest
from django.conf import settings
from django.test import Client as Browser

from accounts import languages
from accounts.forms import ProfileForm
from accounts.models import AccountEvent, AppNotice, KnownToSite, User

from .helpers import make_user
from .test_hardening import signed_in, staff_browser

pytestmark = pytest.mark.django_db
REAL = [(code, name) for code, name in settings.LANGUAGES if code != settings.DEVLANG]


def picker(html):
    """The picker's markup, and what it offers: [(code, name)]."""
    found = re.search(r'<details class="lang">.*?</details>', html, flags=re.S)
    assert found, "no language picker in the header"
    offered = re.findall(r'<button type="submit" name="language" value="([^"]+)" lang="\1" translate="no"[^>]*>([^<]+)</button>', found.group(0))
    return found.group(0), offered


def changes(user):
    """The account log's lines for a change of language."""
    return list(AccountEvent.objects.filter(user=user, kind="language_changed").values_list("detail", flat=True))


# --- What it shows ---------------------------------------------------------------

def test_a_visitor_is_offered_every_language_named_in_itself(client):
    html, offered = picker(client.get("/accounts/login/").content.decode())
    assert offered == REAL
    assert ("pt-br", "Português (Brasil)") in offered and ("cs", "Čeština") in offered
    assert 'action="/language/" method="post"' in html and 'name="next" value="/accounts/login/"' in html


def test_closed_it_shows_two_letters_and_the_language_in_use_is_marked(client):
    html, _ = picker(client.get("/accounts/login/").content.decode())
    assert '<span translate="no">EN</span>' in html
    assert re.search(r'value="en" lang="en" translate="no" aria-current="true">English<', html)
    assert html.count("aria-current") == 1
    assert '<span class="lang-label">Language</span>' in html  # two letters alone say little to a screen reader


def test_brazilian_portuguese_is_pt(client):
    client.post("/language/", {"language": "pt-br", "next": "/accounts/login/"})
    page = client.get("/accounts/login/").content.decode()
    assert '<html lang="pt-br">' in page
    html, _ = picker(page)
    assert '<span translate="no">PT</span>' in html
    assert re.search(r'value="pt-br" lang="pt-br" translate="no" aria-current="true">', html)
    assert languages.short("pt-br") == "PT" and languages.short("cs") == "CS"


def test_it_is_in_the_header_signed_in_and_in_the_admin():
    member = signed_in(make_user("frodo", language="de"))
    html, offered = picker(member.get("/").content.decode())
    assert offered == REAL and '<span translate="no">DE</span>' in html
    # Before Sign Out, which stays the last thing in the header
    page = member.get("/").content.decode()
    assert page.index('<details class="lang">') < page.index('class="sign-out"')

    html, offered = picker(staff_browser().get("/admin/").content.decode())
    assert ("fr", "Français") in offered and 'name="next" value="/admin/"' in html


def test_both_places_a_language_is_chosen_offer_the_same():
    member, admin = make_user("frodo"), make_user("root", is_staff=True)
    for user in (member, admin):
        assert ProfileForm(instance=user).fields["language"].choices == languages.offered(user)
        assert picker(signed_in(user).get("/").content.decode())[1] == languages.offered(user)
    assert languages.offered(member) == languages.offered() == REAL  # a visitor's, too
    assert languages.offered(admin) == REAL + [(settings.DEVLANG, "DevLang")]  # the tests run as a dev machine


# --- Choosing: a visitor ------------------------------------------------------------

def test_a_visitor_s_choice_is_for_this_browser_and_returns_to_the_page(client):
    response = client.post("/language/", {"language": "fr", "next": "/accounts/signup/"})
    assert response.status_code == 302 and response["Location"] == "/accounts/signup/"
    assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == "fr"
    assert '<html lang="fr">' in client.get("/accounts/signup/").content.decode()
    assert '<html lang="en">' in Browser().get("/accounts/signup/").content.decode()  # another browser's is its own


def test_it_goes_back_to_nowhere_but_this_site(client):
    response = client.post("/language/", {"language": "fr", "next": "https://elsewhere.example/"})
    assert response.status_code == 302 and response["Location"] == "/"


def test_a_language_the_site_does_not_have_changes_nothing(client):
    response = client.post("/language/", {"language": "tlh", "next": "/accounts/login/"})
    assert response.status_code == 302 and settings.LANGUAGE_COOKIE_NAME not in response.cookies
    member = make_user("frodo")
    signed_in(member).post("/language/", {"language": "tlh", "next": "/"})
    assert User.objects.get(pk=member.pk).language == "en" and not changes(member)


def test_it_is_chosen_by_post_only(client):
    assert client.get("/language/").status_code == 405
    assert client.get("/i18n/setlang/").status_code == 404  # Django's own address for it is not offered beside this one


def test_a_choice_needs_the_page_s_own_token():
    strict = Browser(enforce_csrf_checks=True)
    assert strict.post("/language/", {"language": "fr", "next": "/accounts/login/"}).status_code == 403


# --- Choosing: someone signed in -----------------------------------------------------

def test_signed_in_it_changes_the_account_as_the_profile_does(settings):
    settings.NOTIFY_RECEIVERS = {"redbook": {"url": "http://127.0.0.1:9/hooks", "secret": "r" * 64}}
    user = make_user("frodo")
    KnownToSite.objects.create(user=user, site="redbook", how=KnownToSite.SIGN_IN)
    browser = signed_in(user)

    response = browser.post("/language/", {"language": "pl", "next": "/accounts/email/"})
    assert response.status_code == 302 and response["Location"] == "/accounts/email/"
    user.refresh_from_db()
    assert user.language == "pl"
    assert '<html lang="pl">' in browser.get("/accounts/email/").content.decode()
    # The account log has it, and the sites that know the account are told
    assert changes(user) == ["en -> pl"]
    assert [(n.app, n.kind) for n in AppNotice.objects.all()] == [("redbook", "account")]
    # It is the account's, not the browser's: another browser signed in to it has it too
    assert '<html lang="pl">' in signed_in(user).get("/").content.decode()
    # And the profile's Language field shows it
    assert re.search(r'<option value="pl" selected>Polski</option>', browser.get("/").content.decode())


def test_choosing_the_language_already_in_use_is_not_a_change():
    user = make_user("frodo", language="it")
    signed_in(user).post("/language/", {"language": "it", "next": "/"})
    assert not changes(user) and not AppNotice.objects.exists()


def test_it_stays_chosen_in_this_browser_after_signing_out():
    browser = signed_in(make_user("frodo"))
    browser.post("/language/", {"language": "es", "next": "/"})
    browser.post("/accounts/logout/")
    assert '<html lang="es">' in browser.get("/accounts/login/").content.decode()


def test_devlang_is_an_admin_s_to_choose_here_too():
    member, admin = make_user("frodo"), make_user("root", is_staff=True)
    signed_in(member).post("/language/", {"language": settings.DEVLANG, "next": "/"})
    assert User.objects.get(pk=member.pk).language == "en"
    signed_in(admin).post("/language/", {"language": settings.DEVLANG, "next": "/"})
    assert User.objects.get(pk=admin.pk).language == settings.DEVLANG


# --- Its script and its styles ---------------------------------------------------------

def test_the_site_and_the_admin_both_load_what_closes_it(client):
    assert re.search(r'<script src="/static/bars\.js" defer></script>', client.get("/accounts/login/").content.decode())
    assert re.search(r'<script src="/static/bars\.js" defer></script>', staff_browser().get("/admin/").content.decode())


def test_without_javascript_it_is_hidden_with_the_rest_of_the_site():
    from pathlib import Path

    assert ".lang," in (Path(settings.BASE_DIR) / "static" / "nojs.css").read_text()


def test_no_template_comment_shows_in_the_header(client):
    """A {# #} comment may not run over a line: one that did was drawn on every page."""
    assert "{#" not in client.get("/accounts/login/").content.decode()


@pytest.mark.parametrize("address, back", [
    ("/accounts/login/?next=/identity/o/authorize%3Fclient_id%3Dgemp", "/accounts/login/?next=/identity/o/authorize%3Fclient_id%3Dgemp"),
    ("/identity/o/logout?id_token_hint=secret-token&client_id=redbook", "/identity/o/logout"),
    ("/accounts/discord/login/callback/?code=one-use&state=x", "/accounts/discord/login/callback/"),
])
def test_the_picker_returns_to_the_page_without_a_query_that_carries_a_secret(client, address, back):
    """The picker's way back is the page as it is, so that someone mid-way into an app's
    sign-in stays on course; except where the query holds an ID token or a provider's code,
    which are not written into the page, nor sent to it a second time."""
    from django.template import Context, Template
    from django.test import RequestFactory

    request = RequestFactory().get(address)
    assert Template("{% load argonauth %}{% return_here %}").render(Context({"request": request})) == back.replace("&", "&amp;")
