"""Ketura's fourth round, 2026-11-23: where to next, Send Again, DevLang, first paint."""
import gettext
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.test import Client as Browser

from accounts.models import User

from .helpers import PASSWORD, make_user, sign_up
from .test_hardening import signed_in
from .test_settings import PROD, load

pytestmark = pytest.mark.django_db
APP = Path(__file__).resolve().parent.parent / "app"


# --- Where to next (APP-07) ----------------------------------------------------

def test_the_page_after_sign_in_offers_the_council_sites(settings):
    settings.APP_LINKS = [  # what ARGONAUTH_APP_URL_<SITE> make of a docker/.env naming all four
        {"key": "gemp", "label": "GEMP", "url": "https://gemp.example.org/gemp-lotr/"},
        {"key": "redbook", "label": "RedBook", "url": "https://redbook.example.org/"},
        {"key": "wiki", "label": "LOTR-TCG Wiki", "url": "https://wiki.example.org/"},
        {"key": "forum", "label": "PC Forum", "url": "https://forum.example.org/"},
    ]
    make_user("frodo")
    browser = Browser()
    response = browser.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True)
    body = response.content.decode()
    found = re.findall(r'<a class="button" href="([^"]+)" data-app="(\w+)" translate="no">([^<]+)</a>', body)
    assert found == [
        ("https://gemp.example.org/gemp-lotr/", "gemp", "GEMP"),
        ("https://redbook.example.org/", "redbook", "RedBook"),
        ("https://wiki.example.org/", "wiki", "LOTR-TCG Wiki"),
        ("https://forum.example.org/", "forum", "PC Forum"),
    ]
    assert body.index('class="where-next"') < body.index("<h1>Profile</h1>")  # above everything else on the page


def test_a_site_can_be_pointed_elsewhere_or_switched_off():
    code = "import django; from django.conf import settings; django.setup(); print([(a['key'], a['url']) for a in settings.APP_LINKS])"
    import os
    import subprocess
    import sys

    env = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **PROD,
           "ARGONAUTH_APP_URL_GEMP": "https://gemp.example.org/gemp-lotr/sso", "ARGONAUTH_APP_URL_FORUM": "off",
           "ARGONAUTH_APP_URL_REDBOOK": "https://redbook.example.org/", "ARGONAUTH_APP_URL_WIKI": "",
           "ARGONAUTH_APP_URL_REFERENCE": "http://localhost:1632/login"}
    out = subprocess.run([sys.executable, "-c", code], cwd=APP, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == str([
        ("gemp", "https://gemp.example.org/gemp-lotr/sso"),
        ("redbook", "https://redbook.example.org/"),
    ])  # no wiki (no address), no forum (off); and no reference client outside a dev machine


# --- Send Again (ENT-18) ---------------------------------------------------------

def button(body):
    found = re.search(r'<button type="submit" class="secondary" data-countdown="(\d+)">Send Again</button>', body)
    return int(found.group(1)) if found else None


def lapse(email):
    cache.delete(f"verification-sent:{email}")
    # allauth keeps its own count of sends per address; that window has passed too
    cache.clear()


def test_the_verify_page_has_a_send_again_button_that_waits(client):
    assert sign_up(client)["Location"] == "/accounts/confirm-email/"
    assert len(mail.outbox) == 1
    wait = button(client.get("/accounts/confirm-email/").content.decode())
    assert settings.RESEND_SECONDS - 2 <= wait <= settings.RESEND_SECONDS == 60

    # Pressed before the time is up (a second tab, a script): nothing more goes out
    assert client.post("/accounts/confirm-email/send-again/")["Location"] == "/accounts/confirm-email/"
    assert len(mail.outbox) == 1

    lapse("frodo@example.com")
    assert button(client.get("/accounts/confirm-email/").content.decode()) == 0
    response = client.post("/accounts/confirm-email/send-again/", follow=True)
    body = response.content.decode()
    assert "Verification email sent again to frodo@example.com." in body
    assert len(mail.outbox) == 2 and mail.outbox[1].to == ["frodo@example.com"]
    assert "/accounts/confirm-email/" in mail.outbox[1].body
    assert button(body) >= settings.RESEND_SECONDS - 2  # and the wait starts again


def test_send_again_after_signing_in_unverified(client):
    sign_up(client)
    other = Browser()  # a different browser, later
    lapse("frodo@example.com")
    mail.outbox.clear()
    assert other.post("/accounts/login/", {"login": "Frodo", "password": PASSWORD})["Location"] == "/accounts/confirm-email/"
    assert len(mail.outbox) == 1  # signing in sent it
    assert button(other.get("/accounts/confirm-email/").content.decode()) >= settings.RESEND_SECONDS - 2
    lapse("frodo@example.com")
    other.post("/accounts/confirm-email/send-again/")
    assert len(mail.outbox) == 2


def test_send_again_looks_the_same_for_an_address_that_has_an_account(client):
    """Registering with a taken address shows the same page; the button must not give it away."""
    make_user("sam")
    real, fake = Browser(), Browser()
    sign_up(real, username="Frodo", email="frodo@example.com")
    sign_up(fake, username="Imposter", email="sam@example.com")
    assert User.objects.count() == 2

    def shape(browser):
        body = browser.get("/accounts/confirm-email/").content.decode()
        return re.sub(r'value="[^"]+"|data-countdown="\d+"|\w+@example\.com', "", body[body.index("<main"):body.index("</main>")])

    assert shape(real) == shape(fake)
    assert button(real.get("/accounts/confirm-email/").content.decode()) > 50
    assert button(fake.get("/accounts/confirm-email/").content.decode()) > 50

    lapse("frodo@example.com")
    lapse("sam@example.com")
    mail.outbox.clear()
    said = []
    for browser, email in ((real, "frodo@example.com"), (fake, "sam@example.com")):
        body = browser.post("/accounts/confirm-email/send-again/", follow=True).content.decode()
        assert f"Verification email sent again to {email}." in body
        said.append(body.replace(email, "X").count("Verification email sent again to X."))
    assert said == [1, 1]
    # What actually went: a verification link to the new person, "you already have an account" to sam
    assert "/accounts/confirm-email/" in mail.outbox[0].body and mail.outbox[0].to == ["frodo@example.com"]
    assert "/accounts/confirm-email/" not in mail.outbox[1].body and mail.outbox[1].to == ["sam@example.com"]


def test_no_button_for_a_browser_that_is_not_waiting_on_anything(client):
    assert button(client.get("/accounts/confirm-email/").content.decode()) is None
    assert client.post("/accounts/confirm-email/send-again/")["Location"] == "/accounts/confirm-email/"
    assert client.get("/accounts/confirm-email/send-again/").status_code == 405
    assert not mail.outbox


# --- DevLang (LAY-09) ------------------------------------------------------------

CATALOG = APP / "locale" / "xx" / "LC_MESSAGES"


def test_devlang_exists_only_on_a_dev_machine():
    assert (settings.DEVLANG, "DevLang") in settings.LANGUAGES  # the tests run as a dev machine
    code = "import django; from django.conf import settings; django.setup(); print([c for c, _ in settings.LANGUAGES])"
    import os
    import subprocess
    import sys

    env = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **PROD}
    out = subprocess.run([sys.executable, "-c", code], cwd=APP, env=env, capture_output=True, text=True)
    assert out.stdout.strip() == "['en', 'fr', 'cs', 'pl', 'pt-br', 'es', 'de', 'it']", out.stderr
    assert load(PROD).returncode == 0


def test_devlang_is_offered_to_admins_only(client):
    option = 'value="xx"'  # in the profile's Language field, or the header's picker
    assert option not in client.get("/accounts/login/").content.decode()
    assert option not in signed_in(make_user("frodo")).get("/").content.decode()
    member = signed_in(make_user("sam"))
    assert member.post("/", {"display_name": "Sam", "language": "xx"}).status_code == 200  # refused
    assert User.objects.get(username="sam").language == "en"

    admin = signed_in(make_user("root", is_staff=True))
    assert admin.get("/").content.decode().count(option) == 2  # the field and the picker
    assert admin.post("/", {"display_name": "Root", "language": "xx"}).status_code == 302
    assert User.objects.get(username="root").language == "xx"


def test_devlang_is_a_real_catalog_of_english_between_marks():
    catalog = gettext.GNUTranslations((CATALOG / "django.mo").open("rb"))
    # Ours, allauth's and Django's, singular and plural
    assert catalog.gettext("Request Username Change") == "##Request Username Change##"
    assert catalog.gettext("Verify Your Email Address") == "##Verify Your Email Address##"
    assert catalog.gettext("This field is required.") == "##This field is required.##"
    one, many = "You have added %(count)s security key.", "You have added %(count)s security keys."
    assert catalog.ngettext(one, many, 1) == f"##{one}##"
    assert catalog.ngettext(one, many, 5) == f"##{many}##"
    # Formats in disguise are left alone, so dates stay as they are in English
    assert catalog.gettext("DATE_FORMAT") == "DATE_FORMAT"
    # Every sentence in the .po is marked, and the .mo (what Django reads) says the same
    entries = po_entries()
    assert len(entries) > 1200
    for msgid, msgstr in entries.items():
        assert msgstr.strip().startswith("##") and msgstr.strip().endswith("##"), msgid
        assert catalog.gettext(msgid) == msgstr or "msgctxt" in msgid, msgid


def po_entries():
    """{msgid: msgstr} for the catalog's ordinary entries (no context, no plural), long ones included."""
    entries, field, parts = {}, None, {}
    for line in (CATALOG / "django.po").read_text().splitlines() + [""]:
        if line.startswith('"') and field:
            parts[field] += line[1:-1]
        elif line.startswith(("msgid ", "msgstr ", "msgctxt ", "msgid_plural ", "msgstr[")):
            field, _, rest = line.partition(" ")
            parts[field] = rest[1:-1]
        elif not line.strip():
            if parts.get("msgid") and set(parts) == {"msgid", "msgstr"}:
                unescape = lambda t: t.replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")  # noqa: E731
                entries[unescape(parts["msgid"])] = unescape(parts["msgstr"])
            field, parts = None, {}
    return entries


def test_the_devlang_catalog_has_every_sentence_in_the_templates():
    """Catches a sentence added without rebuilding DevLang (update_translations.py)."""
    known = set(po_entries())
    missing = []
    for template in (APP / "templates").rglob("*"):
        if template.suffix not in (".html", ".txt"):
            continue
        for _quote, sentence in re.findall(r"""\{%\s*trans(?:late)?\s+(["'])(.+?)\1""", template.read_text()):
            if sentence not in known:
                missing.append((template.name, sentence))
    assert not missing, f"not in DevLang; run `python update_translations.py` and commit app/locale: {missing[:5]}"


def test_pages_in_devlang_have_the_marks_on_our_sentences(settings):
    settings.APP_LINKS = [{"key": "gemp", "label": "GEMP", "url": "http://localhost:17001/gemp-lotr/"}]
    admin = signed_in(make_user("root", is_staff=True, language="xx"))
    body = admin.get("/").content.decode()
    assert '<html lang="xx"' in body
    for sentence in ("Profile", "Request Username Change", "Save Changes", "Sign Out", "You're signed in. Where to?"):
        assert f"##{sentence}##" in body, sentence


# --- First paint -------------------------------------------------------------------

def test_the_page_stays_hidden_until_the_last_stylesheet_shows_it(client):
    """The hiding is first-paint.js's (on <html>), run before the stylesheets; argonauth.css,
    the last of them, shows the page. Nothing in the page itself is hidden (audit S-17)."""
    body = client.get("/accounts/login/").content.decode()
    assert "<body hidden" not in body and "<html hidden" not in body and '<meta name="color-scheme" content="dark">' in body
    head = body[:body.index("<noscript>")]
    assert re.search(r'<script src="/static/first-paint\.js"></script>', head)
    assert head.index("first-paint.js") < head.index('rel="stylesheet" href="/static/tokens.css"')
    sheets = re.findall(r'<link rel="stylesheet" href="/static/([\w-]+)\.css">', head)
    assert sheets == ["tokens", "bars", "argonauth"]
    css = (APP / "static" / "argonauth.css").read_text()
    assert re.search(r"html\[hidden\] \{ display: block; \}", css)
    assert 'root.setAttribute("hidden", "")' in (APP / "static" / "first-paint.js").read_text()
    for other in ("tokens.css", "bars.css"):
        assert "body" not in re.sub(r"/\*.*?\*/", "", (APP / "static" / other).read_text(), flags=re.S)
