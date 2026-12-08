"""Bring every language's catalog up to date with the site's text.

    python update_translations.py        (in the repository's root; needs GNU gettext)

which is this command with settings that need no .env or database.

Run it after adding or changing any text on the site, and commit what it writes under
locale/. For each language in settings.LANGUAGES but English it:

  - gathers the site's sentences into locale/<language>/LC_MESSAGES/django.po, creating
    the file for a language that has none. Translations already there are kept. A
    sentence whose English changed keeps its old translation, marked "fuzzy" for the
    translator to look at again (a fuzzy translation is not shown: the page falls back
    to English for it). A sentence no longer on the site is dropped;
  - compiles django.mo beside it, which is what the site reads, and refuses a translation
    whose placeholders do not match its English;
  - says how many sentences are still to translate.

Then it rebuilds DevLang (make_devlang), so this one command is all that a change of text
needs. A translator's part is docs/TRANSLATING.md.

English has no catalog of this kind: its sentences are in the templates and code.
locale/en only rewords some of allauth's and Django's (accounts/reworded.py).
"""
import re
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils.translation import to_locale

from accounts.catalogs import entries, gather, header_line, need, run

GUIDE = "docs/TRANSLATING.md"


def translated_languages():
    """(code, name, locale folder) of each language that has a translator's catalog."""
    return [
        (code, name, to_locale(code)) for code, name in settings.LANGUAGES
        if code not in (settings.LANGUAGE_CODE, settings.DEVLANG)
    ]


def tidy(text, name, locale):
    """The header as this project keeps it: no placeholders, and no dates that would make
    every run a change."""
    if "SOME DESCRIPTIVE TITLE" in text:
        top = (
            f"# {name}, for the Player's Council account site.\n"
            f"# Translators: how to work on this file is in {GUIDE}.\n"
            "# The sentences are gathered by `python update_translations.py`: translate the\n"
            "# msgstr lines and leave everything else as it is.\n"
        )
        text = re.sub(r"\A(#[^\n]*\n)*", top, text, count=1)
    head, sep, rest = text.partition("\n\n")
    head = head.replace("#, fuzzy\n", "")  # the header's own, set when the file is first made
    for line in ("POT-Creation-Date", "PO-Revision-Date", "Last-Translator", "Language-Team", "Report-Msgid-Bugs-To"):
        head = header_line(head, line)
    head = header_line(head, "Project-Id-Version", "PC Account")
    head = header_line(head, "Language", locale)
    return head + sep + plural_slots(rest, int(re.search(r"nplurals=(\d+)", head).group(1)))


def plural_slots(body, forms):
    """Give every sentence with a plural as many msgstr[n] lines as the language has plural
    forms (Polish and Czech have four). gettext writes two, whatever the language, and a
    translator would have to know to add the rest."""
    def complete(match):
        block = match.group(0)
        have = len(re.findall(r"^msgstr\[\d+\] ", block, flags=re.M))
        return block + "".join(f'\nmsgstr[{n}] ""' for n in range(have, forms))

    return re.sub(r'^msgid_plural .*(?:\n".*")*(?:\nmsgstr\[\d+\] ".*"(?:\n".*")*)+', complete, body, flags=re.M)


def left_to_do(po_text):
    """(sentences, not yet translated, to look at again)."""
    found = entries(po_text)
    untranslated = sum(1 for e in found if not all(e["msgstr"]) and not e["fuzzy"])
    return len(found), untranslated, sum(1 for e in found if e["fuzzy"])


class Command(BaseCommand):
    help = "After any change to the site's text: update every language's catalog, compile them, rebuild DevLang"

    def handle(self, *args, **options):
        need("xgettext", "msguniq", "msgmerge", "msgattrib", "msgfmt")
        root = Path(settings.LOCALE_PATHS[0])
        for code, name, locale in translated_languages():
            gather(locale, add_location="file", no_obsolete=True)
            po = root / locale / "LC_MESSAGES" / "django.po"
            po.write_text(tidy(po.read_text(encoding="utf-8"), name, locale), encoding="utf-8")
            run("msgfmt", "--check-format", "-o", str(po.with_suffix(".mo")), str(po))
            total, untranslated, fuzzy = left_to_do(po.read_text(encoding="utf-8"))
            self.stdout.write(
                f"{name} ({locale}): {total} sentences, {untranslated} to translate, {fuzzy} to look at again"
            )
        call_command("make_devlang", stdout=self.stdout)
