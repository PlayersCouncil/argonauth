"""Asking for a different username (Ketura, 2026-11-22).

Nobody changes their own username. The profile page has a "Request Username
Change" button; the request (the name wanted, and why) goes to the moderation
queue, where an admin approves or declines it. Approving makes the change.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from modqueue import kinds, queue
from modqueue.models import Item

from .reserved import check_username_available, hold_previous_username

KIND = "username_change"


def pending_for(user):
    return Item.objects.filter(kind=KIND, subject=user, status=Item.OPEN).first()


def request_change(user, requested, reason):
    return queue.add(
        KIND,
        subject=user,
        title=f"{user.username} asks to become {requested}",
        data={"current": user.username, "requested": requested},
        note=reason,
    )


def withdraw(item, user):
    queue.address(item, user, action=queue.WITHDRAWN)


def _tell(user, template, context):
    if not user.email:
        return
    with translation.override(user.language):
        send_mail(
            settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + _("Your username request"),
            render_to_string(template, {**context, "user": user, "site_url": settings.SITE_URL}),
            None,
            [user.email],
            fail_silently=True,  # the decision stands whatever the mail does
        )


def _approve(item, by, note):
    user, requested = item.subject, item.data["requested"]
    if user is None or user.erased_at:
        raise ValidationError(_("That account no longer exists. Mark the item addressed instead."))
    # The name was free when it was asked for; it may not be by now
    check_username_available(requested, user)
    previous = user.username
    user.username = requested
    user.username_changed_at = timezone.now()
    user.save()
    hold_previous_username(user, previous)
    _tell(user, "account/email/username_request_approved.txt", {"previous": previous, "note": note})
    return _("%(previous)s is now %(requested)s, and has been emailed.") % {"previous": previous, "requested": requested}


def _decline(item, by, note):
    if item.subject is not None and not item.subject.erased_at:
        _tell(
            item.subject,
            "account/email/username_request_declined.txt",
            {"requested": item.data["requested"], "note": note},
        )
    return _("Declined. %(name)s has been emailed, with your note if you wrote one.") % {"name": item.data["current"]}


def register():
    kinds.register(
        kinds.Kind(
            key=KIND,
            label=gettext_lazy("Username change"),
            template="modqueue/username_change.html",
            title=lambda item: _("%(current)s asks to become %(requested)s") % item.data,
            decisions=(
                kinds.Decision(
                    "approved", gettext_lazy("Approve"), _approve, done=gettext_lazy("approved this"),
                    confirm=gettext_lazy("Change this account's username now? Apps are told the new name the next time the person signs in."),
                ),
                kinds.Decision(
                    "declined", gettext_lazy("Decline"), _decline, done=gettext_lazy("declined this"), danger=True
                ),
            ),
        )
    )
