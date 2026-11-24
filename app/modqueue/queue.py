"""Everything that changes the queue goes through here."""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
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
                        {"item": item, "title": title, "note": note, "url": item_url(item), "site_url": settings.SITE_URL},
                    ),
                    None,
                    [admin.email],
                )
        except Exception:  # noqa: BLE001
            log.exception("Could not email %s about queue item %s", admin.username, item.pk)


def _event(item, by, action, note=""):
    Event.objects.create(item=item, user=by, action=action, note=note.strip())
    item.save()  # moves updated_at


@transaction.atomic
def address(item, by, note="", action=ADDRESSED):
    if not item.is_open:
        return
    item.status = Item.ADDRESSED
    _event(item, by, action, note)


@transaction.atomic
def reopen(item, by, note=""):
    if item.is_open:
        return
    item.status = Item.OPEN
    _event(item, by, REOPENED, note)


@transaction.atomic
def add_note(item, by, note):
    _event(item, by, NOTE, note)


@transaction.atomic
def decide(item, by, decision_key, note=""):
    """Run one of the kind's decisions on an open item. Returns the sentence for the admin.
    ValidationError from the decision passes through and nothing is changed."""
    decision = kinds.get(item.kind).decision(decision_key)
    if decision is None or not item.is_open:
        return None
    said = decision.run(item, by, note.strip())
    address(item, by, note, action=decision.key)
    return said
