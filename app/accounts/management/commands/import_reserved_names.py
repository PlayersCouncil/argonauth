"""Load the names nobody may simply register (mellon-plan 02, "Reserved Names").

    manage.py import_reserved_names                      the fixed words only
    manage.py import_reserved_names --gemp players.csv   plus every Gemp player name

The Gemp file is an export of `SELECT id, name FROM player` with a header
row. Safe to re-run: existing rows are left alone, new names are added. Run
it again when Gemp registration closes, to pick up the last arrivals.
"""
import csv

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from accounts.models import ReservedName
from accounts.validators import USERNAME_MAX_LENGTH


def read_gemp_export(path):
    """Yield (id, name) from the export, undoing what the export tool did to it.

    DBeaver writes a value starting with `-`, `+`, `=` or `@` with a leading
    apostrophe and no quotes (so a spreadsheet will not read it as a formula):
    the player `-Gandalf-` arrives as `'-Gandalf-`.
    """
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        header = [h.strip().lower() for h in next(reader, [])]
        if header[:2] != ["id", "name"]:
            raise CommandError(f"{path}: expected a header row of id,name; got {header}")
        for line, row in enumerate(reader, start=2):
            if len(row) < 2 or not row[0].strip():
                continue
            name = row[1]
            if len(name) > 1 and name[0] == "'" and name[1] in "-+=@":
                name = name[1:]
            yield row[0].strip(), name, line


class Command(BaseCommand):
    help = "Load reserved usernames: the fixed words, and optionally every Gemp player name"

    def add_arguments(self, parser):
        parser.add_argument("--gemp", metavar="CSV", help="Export of Gemp's player table: id,name with a header")

    def handle(self, *args, **options):
        existing = set(ReservedName.objects.values_list("name", flat=True))
        new, skipped = [], []

        for word in settings.RESERVED_USERNAMES:
            if word.lower() not in existing:
                existing.add(word.lower())
                new.append(ReservedName(name=word.lower(), source=ReservedName.FIXED))
        fixed = len(new)

        if options["gemp"]:
            for player_id, name, line in read_gemp_export(options["gemp"]):
                key = name.lower()
                if not name or len(name) > USERNAME_MAX_LENGTH:
                    skipped.append(f"line {line}: {name!r} is not a possible username")
                    continue
                if key in existing:
                    continue  # already reserved (an earlier run, a fixed word, or a name differing only in case)
                existing.add(key)
                new.append(ReservedName(name=key, source="gemp", external_id=player_id))

        ReservedName.objects.bulk_create(new, batch_size=2000)
        self.stdout.write(
            f"Reserved {fixed} fixed word(s) and {len(new) - fixed} Gemp name(s); "
            f"{ReservedName.objects.count()} names are now reserved in all."
        )
        for note in skipped[:20]:
            self.stdout.write("  skipped " + note)
        if len(skipped) > 20:
            self.stdout.write(f"  ...and {len(skipped) - 20} more skipped")
