"""Bring every language's catalog up to date with the site's text, compiled and checked.

    python update_translations.py        (from any folder; needs GNU gettext: apt install gettext)

Run it after adding or changing any text on the site, or any translation, and commit what
it changes under app/locale/. It is `manage.py update_translations` (which says what is
done), run with the test suite's settings so that it needs no .env, database or running
site. docs/TRANSLATING.md is the translator's guide.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "app"), str(ROOT)]
os.environ["DJANGO_SETTINGS_MODULE"] = "tests.settings"

import django  # noqa: E402
from django.core.management import call_command  # noqa: E402

django.setup()
call_command("update_translations")
