"""Everything that changes the queue goes through here."""
import logging
import re
import unicodedata

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from argonauth.mailout import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _

from . import kinds
from .models import Event, Item

log = logging.getLogger(__name__)

# Event actions the queue itself writes; a kind's decisions add their own keys
REQUESTED, ADDRESSED, REOPENED, NOTE, WITHDRAWN = "requested", "addressed", "reopened", "note", "withdrawn"
# Closed by the system because what was asked for was overtaken (a username request,
# once an admin has renamed the person another way)
SUPERSEDED = "superseded"


def superseded_sentence():
    return _("{who} closed this: it was overtaken by another change, so it no longer applies")


def item_url(item):
    return f"{settings.SITE_URL}{reverse('mod_queue')}?item={item.pk}"


def staff():
    return get_user_model().objects.filter(is_staff=True, is_active=True)


def open_count():
    return Item.objects.filter(status=Item.OPEN).count()


@transaction.atomic
def add(kind, subject, title, data=None, note=""):
    """A new item, and an email about it to every admin."""
    item = Item.objects.create(kind=kind, subject=subject, title=title[:255], data=data or {})
    Event.objects.create(item=item, user=subject, action=REQUESTED, note=note)
    transaction.on_commit(lambda: _tell_staff(item, note))
    return item


# The rule for text a stranger typed that goes into a mail to the admins (audit Q-18,
# N4-K3-04, W-19): nothing in it can be turned into a link by a mail program, and honest text
# stays readable. In order:
#  1. Compatibility forms are folded to the letters they stand for (NFKC: circled and fullwidth
#     letters, the fullwidth and small full stops), and invisible formatting characters (soft
#     hyphen, zero-width spaces and joiners, direction marks: Unicode's "Cf") are dropped.
#     So are the few marks that domain names ignore though they are not formatting characters
#     (the combining grapheme joiner and the variation selectors: IDNA maps them to nothing,
#     fifth pass N5-L3-02). A browser or IDNA folds and drops all of these the same way, so a
#     host name hidden by them is brought into view, where 2 and 3 find it. Accented letters
#     are kept (NFKC composes them).
#  2. An address with a scheme or "www.", or a name with a dot followed by a path, is replaced
#     by "[link removed]".
#  3. Every other dot or ideographic full stop with a letter or digit after it, and a letter,
#     digit or combining mark before it, is written "[.]"; a colon between a letter or digit
#     and a digit or slash, "[:]". So evil.example, evil.com:8080, 1.2.3.4 and
#     admin@evil.example read as evil[.]example and the like, and a sentence's full stop
#     followed by a space is left alone.
_LINKISH = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)\S*|\b[\w-]+(?:\.[\w-]+)+/\S*")
_STOP = re.compile(r"[.\u3002]")
_COLON = re.compile(r":")
QUOTE_LINES = 12


def _ignored_in_names(c):
    """Invisible to IDNA: a formatting character, or one of the marks it maps to nothing."""
    point = ord(c)
    return (
        unicodedata.category(c) == "Cf"
        or point == 0x034F  # combining grapheme joiner
        or 0x180B <= point <= 0x180F  # Mongolian free variation selectors (and its vowel separator)
        or 0xFE00 <= point <= 0xFE0F  # variation selectors
        or 0xE0100 <= point <= 0xE01EF  # variation selectors supplement
    )


def _before(text, at):
    """The character before position `at`, passing over combining marks (Mn, Mc, Me)."""
    at -= 1
    while at >= 0 and unicodedata.category(text[at]).startswith("M"):
        at -= 1
    return text[at] if at >= 0 else ""


def _after(text, at):
    return text[at + 1] if at + 1 < len(text) else ""


def _defuse(text, pattern, replacement, after_ok):
    def one(match):
        at = match.start()
        before = _before(text, at)
        if before.isalnum() and after_ok(_after(text, at)):
            return replacement
        return match.group(0)

    return pattern.sub(one, text)


def harmless(text):
    """`text` with every web link taken out and every other address broken up, so that
    nothing in it can be clicked in a mail program (the rule above)."""
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if not _ignored_in_names(c))
    text = _LINKISH.sub(_("[link removed]"), text)
    text = _defuse(text, _STOP, "[.]", lambda after: after.isalnum())
    return _defuse(text, _COLON, "[:]", lambda after: after.isdigit() or after == "/")


def quoted(note):
    """The person's own words for a mail to the admins, so that they cannot pass for the
    mail's own (audit R-34): made harmless (above), runs of empty lines made one, at most
    QUOTE_LINES lines, and every line marked as quoted."""
    lines, blank = [], False
    for line in harmless(note).splitlines():
        line = line.rstrip()
        if not line.strip():
            if blank or not lines:
                continue
            blank = True
        else:
            blank = False
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) > QUOTE_LINES:
        lines = lines[:QUOTE_LINES] + [_("[more in the mod queue]")]
    return "\n".join(f"    | {line}".rstrip() for line in lines)


def _tell_staff(item, note):
    """The queue has the item whatever the mail does: a failure is logged, not raised."""
    for admin in staff().exclude(email=""):
        try:
            with translation.override(admin.language):
                title = kinds.get(item.kind).title_of(item)
                send_mail(
                    settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + _("Mod Queue: %(title)s") % {"title": title},
                    render_to_string(
                        "modqueue/email/new_item.txt",
                        {"item": item, "title": title, "note": quoted(note) if note else "", "url": item_url(item), "site_url": settings.SITE_URL},
                    ),
                    None,
                    [admin.email],
                )
        except Exception:  # noqa: BLE001
            log.exception("Could not email %s about queue item %s", admin.username, item.pk)


def _event(item, by, action, note=""):
    Event.objects.create(item=item, user=by, action=action, note=note.strip())
    item.save()  # moves updated_at


def _hold(item):
    """The item as it is now, its row held to the end of the transaction: two admins
    acting on one item at once take turns, and the second sees what the first did
    (audit D-11). Refreshes `item` in place too."""
    held = Item.objects.select_for_update().get(pk=item.pk)
    item.status = held.status
    return item


@transaction.atomic
def address(item, by, note="", action=ADDRESSED):
    if not _hold(item).is_open:
        return
    item.status = Item.ADDRESSED
    _event(item, by, action, note)


@transaction.atomic
def reopen(item, by, note=""):
    if _hold(item).is_open:
        return
    item.status = Item.OPEN
    _event(item, by, REOPENED, note)


@transaction.atomic
def add_note(item, by, note):
    _event(item, by, NOTE, note)


def already_decided(item):
    """ "frodo approved this", for an admin who comes to an item someone has closed."""
    last = item.events.exclude(action__in=(REQUESTED, NOTE)).select_related("user").order_by("-at", "-pk").first()
    if last is None:
        return _("That can't be done to this item any more. Nothing was changed, and no email was sent.")
    # The same whole sentences the item's log uses ("{who} declined this")
    sentences = {d.key: d.done or "{who}: " + str(d.label) for d in kinds.get(item.kind).decisions}
    sentences.update({
        ADDRESSED: _("{who} marked this addressed"), WITHDRAWN: _("{who} withdrew the request"),
        SUPERSEDED: superseded_sentence(),
    })
    who = last.user.username if last.user else _("someone")
    return _("That can't be done to this item any more: %(what)s first. Nothing was changed, and no email was sent.") % {
        "what": str(sentences.get(last.action, "{who}: " + last.action)).replace("{who}", who),
    }


@transaction.atomic
def decide(item, by, decision_key, note=""):
    """Run one of the kind's decisions on an open item. Returns the sentence for the admin.
    ValidationError from the decision passes through and nothing is changed."""
    kind = kinds.get(item.kind)
    decision = kind.decision(decision_key)
    if decision is None:
        return None
    if not _hold(item).is_open:
        # Someone else decided it first (two admins, or a double click): nothing is run
        # again and nobody is emailed again
        raise ValidationError(already_decided(item))
    said = decision.run(item, by, note.strip())
    address(item, by, note, action=decision.key)
    return said
