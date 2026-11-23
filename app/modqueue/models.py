"""The moderation queue: things waiting for an admin (Ketura, 2026-11-22).

Modelled on Red Book's: an item is never deleted, only marked addressed, and
everything done to it is kept as an event with who, when and a note, so that an
addressed item can still be looked up later. (The one exception is erasing an
account, which removes that account's items along with its other personal data.)
"""
from django.db import models
from django.utils.translation import gettext_lazy as _


class Item(models.Model):
    OPEN, ADDRESSED = "open", "addressed"
    STATUSES = [(OPEN, _("Open")), (ADDRESSED, _("Addressed"))]

    # What sort of thing it is: a key of modqueue.kinds.KINDS
    kind = models.CharField(max_length=30)
    status = models.CharField(max_length=10, choices=STATUSES, default=OPEN)
    # The account it is about
    subject = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="queue_items"
    )
    title = models.CharField(max_length=255)
    # Whatever the kind needs to act on it later (a username request: the names)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        indexes = [models.Index(fields=["status", "updated_at"])]

    @property
    def is_open(self):
        return self.status == self.OPEN

    def __str__(self):
        return f"#{self.pk} {self.title} ({self.status})"


class Event(models.Model):
    """One thing done to an item. Never edited."""

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="events")
    # Who did it; empty for the system
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=20)
    note = models.TextField(blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at", "pk"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.action}"
