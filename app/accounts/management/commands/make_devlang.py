"""Rebuild DevLang, the dev-only language in which every sentence is the English
one with ## at each end (Ketura, 2026-11-23).

    python manage.py make_devlang        (from app/, on a machine with GNU gettext)

Run it after adding or changing any text on the site, and commit the two files
it writes: locale/xx/LC_MESSAGES/django.po and django.mo. tests/test_devlang.py
fails when they are out of date.

DevLang is a complete, ordinary language as far as the translation system
goes. The catalog holds every sentence that can appear on the site:
  - Argonauth's own, gathered from the templates and code as for any language
    (this is `makemessages`);
  - allauth's and Django's, taken from the English catalogs they ship.
Nothing is produced as pages are served: the ## are in the file.

A few of Django's "sentences" are settings in disguise (DATE_FORMAT and the
like, which a translation replaces with a date format). Those are left out,
so dates and numbers keep their English form.
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import allauth
import django
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

MARK = "##"
# msgids that are formats, not words: translating them changes how dates and numbers are written
NOT_WORDS = (
    r"^(DATE_FORMAT|DATETIME_FORMAT|TIME_FORMAT|YEAR_MONTH_FORMAT|MONTH_DAY_FORMAT|SHORT_DATE_FORMAT"
    r"|SHORT_DATETIME_FORMAT|FIRST_DAY_OF_WEEK|DECIMAL_SEPARATOR|THOUSAND_SEPARATOR|NUMBER_GROUPING)$"
)
# Run by msgfilter once per translation, which arrives on stdin: put the marks
# round the words, inside any line breaks or spaces the sentence starts or ends with.
BOOKEND = (
    "import re, sys\n"
    "text = sys.stdin.read()\n"
    "lead, core, trail = re.match(r'^(\\s*)(.*?)(\\s*)$', text, re.S).groups()\n"
    f"sys.stdout.write(lead + '{MARK}' + core + '{MARK}' + trail if core else text)\n"
)


def english_catalogs():
    """The English .po files of Django (its core and each contrib app) and of allauth."""
    root = Path(django.__file__).parent
    found = [root / "conf/locale/en/LC_MESSAGES/django.po"]
    found += sorted(root.glob("contrib/*/locale/en/LC_MESSAGES/django.po"))
    found += [Path(allauth.__file__).parent / "locale/en/LC_MESSAGES/django.po"]
    return [str(p) for p in found if p.is_file()]


def run(*args):
    done = subprocess.run(args, capture_output=True, text=True)
    if done.returncode != 0:
        raise CommandError(f"{args[0]} failed: {done.stderr.strip()[:600]}")
    return done.stdout


class Command(BaseCommand):
    help = "Rebuild the DevLang catalog (locale/xx): every sentence in English between ## marks"

    def handle(self, *args, **options):
        for tool in ("xgettext", "msgcat", "msgen", "msgfilter", "msggrep", "msgfmt"):
            if not shutil.which(tool):
                raise CommandError(f"GNU gettext is needed ({tool} was not found). On Debian or Ubuntu: apt install gettext")
        target = Path(settings.LOCALE_PATHS[0]) / settings.DEVLANG / "LC_MESSAGES"
        target.mkdir(parents=True, exist_ok=True)
        po = target / "django.po"

        # 1. Argonauth's own sentences, gathered the standard way. Starting from nothing
        #    each time, so that a sentence removed from the site leaves the catalog too.
        po.unlink(missing_ok=True)
        call_command("makemessages", locale=[settings.DEVLANG], no_location=True, verbosity=0)
        if not po.is_file():
            raise CommandError("makemessages wrote nothing: run this from the app/ folder")

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            # 2. Add every sentence of Django and allauth. Ours come first and win a tie.
            (tmp / "all.po").write_text(run("msgcat", "--use-first", "--no-location", str(po), *english_catalogs()))
            # 3. Drop the formats-in-disguise
            (tmp / "words.po").write_text(run("msggrep", "--invert-match", "--msgid", "-e", NOT_WORDS, str(tmp / "all.po")))
            # 4. Each translation = its English...
            (tmp / "english.po").write_text(run("msgen", str(tmp / "words.po")))
            # 5. ...between the marks
            (tmp / "bookend.py").write_text(BOOKEND)
            marked = run("msgfilter", "--keep-header", "-i", str(tmp / "english.po"), sys.executable, str(tmp / "bookend.py"))

        header = (
            "# DevLang: every sentence in English between ## marks. A dev-machine language for\n"
            "# finding text the translation system cannot reach (settings.DEVLANG).\n"
            "# Written by `manage.py make_devlang`. Do not edit by hand: run it again.\n"
        )
        marked = re.sub(r"\A(#[^\n]*\n)*", header, marked, count=1)
        def header_line(text, name, value=None):
            """Set one line of the catalog's header, or remove it."""
            line = "" if value is None else f'"{name}: {value}\\n"\n'
            return re.sub(rf'"{name}: [^"]*\\n"\n', lambda _: line, text, count=1)

        for name in ("POT-Creation-Date", "PO-Revision-Date", "Last-Translator", "Language-Team", "Report-Msgid-Bugs-To"):
            marked = header_line(marked, name)  # placeholders, and a date that would make every rebuild a change
        marked = header_line(marked, "Project-Id-Version", "Argonauth DevLang")
        marked = header_line(marked, "Language", settings.DEVLANG)
        marked = header_line(marked, "Plural-Forms", "nplurals=2; plural=(n != 1);")
        marked = marked.replace("#, fuzzy\n", "")
        po.write_text(marked)

        run("msgfmt", "--check-format", "-o", str(target / "django.mo"), str(po))
        count = len(re.findall(r"^msgid ", marked, re.M)) - 1
        self.stdout.write(f"DevLang rebuilt: {count} sentences in {po}")
