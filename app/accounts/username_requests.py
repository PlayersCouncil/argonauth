"""Asking for a different username (Ketura, 2026-11-22).

Nobody changes their own username. The profile page has a "Request Username
Change" button; the request (the name wanted, and why) goes to the moderation
queue, where an admin approves or declines it. Approving makes the change.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from argonauth.mailout import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from modqueue import kinds, queue
from modqueue.models import Item

from .events import record
from .reserved import check_username_available, hold_previous_username

KIND = "username_change"


def pending_for(user):
    return Item.objects.filter(kind=KIND, subject=user, status=Item.OPEN).first()


@transaction.atomic
def request_change(user, requested, reason):
    """One open request per person. The account's row is locked while that is checked, so
    that a burst of the same form cannot open several (audit R-34). Returns None if one
    was already open."""
    get_user_model().objects.select_for_update().get(pk=user.pk)
    if pending_for(user):
        return None
    return queue.add(
        KIND,
        subject=user,
        title=f"{user.username} asks to become {requested}",
        data={"current": user.username, "requested": requested},
        note=reason,
    )


def last_decision(user):
    """The most recent request an admin approved or declined, for the person's own page
    (audit U-25): {"action", "at", "previous", "requested", "note"}, or None."""
    decided = ("approved", "declined")
    for item in Item.objects.filter(kind=KIND, subject=user, status=Item.ADDRESSED).order_by("-updated_at", "-pk")[:5]:
        event = item.events.filter(action__in=decided).order_by("-at", "-pk").first()
        if event is not None:
            return {
                "action": event.action, "at": event.at, "note": event.note,
                "previous": item.data.get("current", ""), "requested": item.data.get("requested", ""),
            }
    return None


def withdraw(item, user):
    queue.address(item, user, action=queue.WITHDRAWN)


def _tell(user, subject, template, context):
    """`subject` is called in the person's language. Each decision has its own, so that the
    inbox shows which way it went (audit U-25)."""
    if not user.email:
        return
    with translation.override(user.language):
        send_mail(
            settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + subject(),
            render_to_string(template, {**context, "user": user, "site_url": settings.SITE_URL}),
            None,
            [user.email],
            fail_silently=True,  # the decision stands whatever the mail does
        )


def rename(user, new, by="", keep=None):
    """Change `user`'s username to `new`, the one way any username is changed: an approved
    request, or an admin's Change Username. Checks that `new` is free (ValidationError if
    not), stamps `username_changed_at`, and holds the old name for the account for a
    while, so that nobody can take it straight away to pass as them (audit N-RC-02).
    Any open username request of theirs other than `keep` (the one being approved) is
    closed as overtaken, with a line in its log saying why: approving it later would
    rename them a second time, from a name they no longer have. `by` is who renamed
    them, as text, for that line. Writes no account-log line of its own beyond the plain
    "username_changed": each caller records who did it. Returns the previous name."""
    check_username_available(new, user)
    previous = user.username
    user.username = new
    user.username_changed_at = timezone.now()
    user.save()
    hold_previous_username(user, previous)
    stale = Item.objects.filter(kind=KIND, subject=user, status=Item.OPEN)
    if keep is not None:
        stale = stale.exclude(pk=keep.pk)
    for item in stale:
        queue.address(
            item, None, action=queue.SUPERSEDED,
            note=f"{by or 'Someone'} changed the username from {previous} to {new}.",
        )
    return previous


def _approve(item, by, note):
    user, requested = item.subject, item.data["requested"]
    if user is None or user.erased_at:
        raise ValidationError(_("That account no longer exists. Mark the item addressed instead."))
    # The name was free when it was asked for; it may not be by now
    by_text = f"admin:{getattr(by, 'username', by)}"
    previous = rename(user, requested, by=by_text, keep=item)
    record(user, "username_request_approved", f"{by_text}: {previous} -> {requested}")
    _tell(
        user,
        lambda: _("Your New Username Is %(name)s") % {"name": requested},
        "account/email/username_request_approved.txt",
        {"previous": previous, "note": note},
    )
    return _("%(previous)s is now %(requested)s, and has been emailed.") % {"previous": previous, "requested": requested}


def _decline(item, by, note):
    if item.subject is not None and not item.subject.erased_at:
        _tell(
            item.subject,
            lambda: _("Your Username Request Was Declined"),
            "account/email/username_request_declined.txt",
            {"requested": item.data["requested"], "note": note},
        )
    return _("Declined. %(name)s has been emailed, with your note if you wrote one.") % {"name": item.data["current"]}


def register():
    kinds.register(
        kinds.Kind(
            key=KIND,
            label=gettext_lazy("Username Change"),
            template="modqueue/username_change.html",
            title=lambda item: _("%(current)s asks to become %(requested)s") % item.data,
            # "You'll get an email either way", the person was told: Approve or Decline, each of which sends one
            must_decide=True,
            decisions=(
                kinds.Decision(
                    "approved", gettext_lazy("Approve"), _approve, done=gettext_lazy("{who} approved this"),
                    confirm=gettext_lazy("Change this account's username now? Apps are told the new name the next time the person signs in."),
                ),
                kinds.Decision(
                    "declined", gettext_lazy("Decline"), _decline, done=gettext_lazy("{who} declined this"), danger=True,
                    confirm=gettext_lazy("Decline this request? The person is emailed now, with your note as the reason if you wrote one."),
                ),
            ),
        )
    )
