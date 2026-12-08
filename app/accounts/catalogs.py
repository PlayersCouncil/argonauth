"""What the two catalog-writing commands share (make_devlang, update_translations):
running GNU gettext's tools, and reading and tidying a .po file."""
import contextlib
import re
import shutil
import subprocess

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError


def need(*tools):
    """Stop with a plain message if GNU gettext is not on this machine."""
    for tool in tools:
        if not shutil.which(tool):
            raise CommandError(f"GNU gettext is needed ({tool} was not found). On Debian or Ubuntu: apt install gettext")


def run(*args):
    done = subprocess.run(args, capture_output=True, text=True)
    if done.returncode != 0:
        raise CommandError(f"{args[0]} failed: {done.stderr.strip()[:600]}")
    return done.stdout


def gather(locale, **options):
    """Django's makemessages for one locale. It reads the folder it is run in, so it is run in
    app/ wherever the command was started: started elsewhere it would gather other folders'
    sentences too, and name every file differently."""
    with contextlib.chdir(settings.BASE_DIR):
        call_command("makemessages", locale=[locale], verbosity=0, **options)


def header_line(text, name, value=None):
    """Set one line of a catalog's header, or remove it (value None)."""
    line = "" if value is None else f'"{name}: {value}\\n"\n'
    return re.sub(rf'"{name}: [^"]*\\n"\n', lambda _: line, text, count=1)


def _text(lines):
    """The string a run of quoted .po lines stands for."""
    joined = "".join(line[line.index('"') + 1:line.rindex('"')] for line in lines)
    return joined.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"').replace("\\\\", "\\")


def entries(po_text):
    """Every entry of a .po file but its header and its obsolete ones, as dicts:
    msgid, msgid_plural (or None), msgctxt (or None), msgstr (a list: one string, or one
    per plural form), fuzzy (bool)."""
    found = []
    for block in re.split(r"\n\s*\n", po_text):
        lines = [line for line in block.split("\n") if line and not line.startswith("#~")]
        fields, field = {}, None
        for line in lines:
            if line.startswith("#"):
                continue
            match = re.match(r'(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?) "', line)
            if match:
                field = match.group(1)
                fields[field] = [line]
            elif line.startswith('"') and field:
                fields[field].append(line)
        if not fields.get("msgid") or not _text(fields["msgid"]):
            continue
        translations = [_text(fields[name]) for name in sorted(fields, key=lambda n: (len(n), n)) if name.startswith("msgstr")]
        found.append({
            "msgid": _text(fields["msgid"]),
            "msgid_plural": _text(fields["msgid_plural"]) if "msgid_plural" in fields else None,
            "msgctxt": _text(fields["msgctxt"]) if "msgctxt" in fields else None,
            "msgstr": translations,
            "fuzzy": any(line.startswith("#,") and "fuzzy" in line for line in lines),
        })
    return found
