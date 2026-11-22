"""Load the words nobody may register as a username (settings.RESERVED_USERNAMES).

    manage.py import_reserved_names

Safe to re-run: existing rows are left alone, new words are added. Run it
after adding a word to the setting. The names of Gemp players are not
reserved (Ketura, 2026-11-22).
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from accounts.models import ReservedName


class Command(BaseCommand):
    help = "Load the reserved usernames from settings.RESERVED_USERNAMES"

    def handle(self, *args, **options):
        existing = set(ReservedName.objects.values_list("name", flat=True))
        new = [
            ReservedName(name=word.lower(), source=ReservedName.FIXED)
            for word in dict.fromkeys(w.lower() for w in settings.RESERVED_USERNAMES)
            if word not in existing
        ]
        ReservedName.objects.bulk_create(new)
        self.stdout.write(
            f"Reserved {len(new)} new word(s); {ReservedName.objects.count()} names are now reserved in all."
        )
