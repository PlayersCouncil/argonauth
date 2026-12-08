"""The translators' catalogs: locale/<language>/LC_MESSAGES/django.po and .mo, one pair
for each language on offer but English (docs/TRANSLATING.md; `manage.py
update_translations` writes and refreshes them).

None of these needs GNU gettext, so a translator can run this file after working on a
catalog: `python -m pytest tests/test_translations.py`."""
import gettext
import re
from collections import Counter
from pathlib import Path

import pytest
from django.conf import settings
from django.utils.translation import to_locale

from accounts.catalogs import entries
from accounts.reworded import REWORDED

APP = Path(__file__).resolve().parent.parent / "app"
LOCALE = APP / "locale"
LANGUAGES = [to_locale(code) for code, _ in settings.LANGUAGES if code not in ("en", settings.DEVLANG)]
REFRESH = "run `python update_translations.py` and commit app/locale/"


def catalog(locale):
    return entries((LOCALE / locale / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8"))


def translated(entry):
    """A translation the site will show: complete, and not waiting for a second look."""
    return all(entry["msgstr"]) and not entry["fuzzy"]


def test_the_languages_on_offer():
    assert LANGUAGES == ["fr", "cs", "pl", "pt_BR", "es", "de", "it"]


@pytest.mark.parametrize("locale", LANGUAGES)
def test_each_language_has_a_catalog_and_its_compiled_form(locale):
    folder = LOCALE / locale / "LC_MESSAGES"
    assert (folder / "django.po").is_file() and (folder / "django.mo").is_file(), REFRESH
    head = (folder / "django.po").read_text(encoding="utf-8").split("\n\n", 1)[0]
    assert f'"Language: {locale}\\n"' in head and "Plural-Forms: nplurals=" in head
    assert "docs/TRANSLATING.md" in head and "fuzzy" not in head


def test_every_catalog_holds_the_same_sentences_and_all_of_the_sites():
    """One refresh covers every language, so none can fall behind the others; and nothing
    a page says is missing from them."""
    key = lambda e: (e["msgctxt"], e["msgid"], e["msgid_plural"])  # noqa: E731
    first = {key(e) for e in catalog(LANGUAGES[0])}
    assert len(first) > 500
    for locale in LANGUAGES[1:]:
        assert {key(e) for e in catalog(locale)} == first, f"{locale}: {REFRESH}"
    known = {msgid for _context, msgid, _plural in first}
    missing = []
    for template in (APP / "templates").rglob("*"):
        if template.suffix in (".html", ".txt"):
            for _quote, sentence in re.findall(r"""\{%\s*trans(?:late)?\s+(["'])(.+?)\1""", template.read_text(encoding="utf-8")):
                if sentence not in known:
                    missing.append((template.name, sentence))
    assert not missing, f"{REFRESH}: {missing[:5]}"


def test_the_sentences_the_site_rewords_are_in_every_catalog():
    """locale/en gives some of allauth's and Django's sentences the site's own English. A
    translator must be asked for those too (accounts/reworded.py), or other languages would
    show allauth's wording where English shows ours."""
    english = (LOCALE / "en" / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
    reworded = {e["msgid"] for e in entries(english)}
    assert reworded == set(REWORDED), "a pair in locale/en has no line in accounts/reworded.py, or the other way round"
    for locale in LANGUAGES:
        assert reworded <= {e["msgid"] for e in catalog(locale)}, f"{locale}: {REFRESH}"


PLACEHOLDER = re.compile(r"%\(\w+\)[sd]|%[sd]|\{\w*\}|%%")
TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]*)")


@pytest.mark.parametrize("locale", LANGUAGES)
def test_no_translation_loses_or_invents_a_placeholder_or_a_tag(locale):
    """`%(name)s`, `{name}` and the HTML tags in a sentence are filled in or drawn by the
    site: a translation must carry exactly the ones its English has."""
    wrong = []
    for entry in catalog(locale):
        if not translated(entry):
            continue
        for number, translation in enumerate(entry["msgstr"]):
            # A plural's first form is the "one" sentence where the language has one; the others answer the plural English
            english = entry["msgid"] if number == 0 or entry["msgid_plural"] is None else entry["msgid_plural"]
            for kind in (PLACEHOLDER, TAG):
                if Counter(kind.findall(english)) != Counter(kind.findall(translation)):
                    wrong.append((english[:60], translation[:60]))
    assert not wrong, f"{locale}: {wrong[:5]}"


@pytest.mark.parametrize("locale", LANGUAGES)
def test_each_sentence_with_a_plural_has_a_place_for_every_form_of_the_language(locale):
    head = (LOCALE / locale / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8").split("\n\n", 1)[0]
    forms = int(re.search(r"nplurals=(\d+)", head).group(1))
    plurals = [e for e in catalog(locale) if e["msgid_plural"] is not None]
    assert plurals and all(len(e["msgstr"]) == forms for e in plurals), REFRESH


@pytest.mark.parametrize("locale", LANGUAGES)
def test_the_compiled_catalog_says_what_the_translators_file_says(locale):
    """The site reads django.mo. One left over from before the last edit of django.po
    would show old translations, or none."""
    with (LOCALE / locale / "LC_MESSAGES" / "django.mo").open("rb") as compiled:
        mo = gettext.GNUTranslations(compiled)
    stale = []
    for entry in catalog(locale):
        key = entry["msgid"] if entry["msgctxt"] is None else f'{entry["msgctxt"]}\x04{entry["msgid"]}'
        key = key if entry["msgid_plural"] is None else (key, 0)
        expected = entry["msgstr"][0] if translated(entry) else None
        if mo._catalog.get(key) != expected:
            stale.append(entry["msgid"][:60])
    assert not stale, f"{locale}: django.mo is out of step with django.po; {REFRESH} (or `manage.py compilemessages`): {stale[:5]}"
