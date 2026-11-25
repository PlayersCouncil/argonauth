from django.conf import settings
from django.db import models

from allauth.idp.oidc.models import Client

from .systems import PROOF_CHOICES, SYSTEM_CHOICES, SYSTEMS, VISIBLE_ALL, VISIBLE_PRIMARY


class Link(models.Model):
    """One old account that an Argonauth account has proven it owns."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="links")
    system = models.CharField(max_length=16, choices=SYSTEM_CHOICES)
    # The old account's own stable ID, as text. Never its name.
    external_id = models.CharField(max_length=64)
    external_name = models.CharField(max_length=100, help_text="The name at linking time, for display")
    proof = models.CharField(max_length=16, choices=PROOF_CHOICES)
    is_primary = models.BooleanField(default=False)
    linked_at = models.DateTimeField(auto_now_add=True)
    linked_by = models.CharField(max_length=120, help_text="The app (client ID) or admin that asserted it")

    class Meta:
        constraints = [
            # An old account belongs to at most one Argonauth account
            models.UniqueConstraint(fields=["system", "external_id"], name="link_one_owner_per_old_account"),
        ]
        indexes = [models.Index(fields=["user", "system"])]
        ordering = ["system", "-is_primary", "linked_at"]

    def __str__(self):
        return f"{self.system}:{self.external_id} ({self.external_name})"

    def as_claim(self):
        claim = {"system": self.system, "id": self.external_id, "name": self.external_name, "proof": self.proof}
        if self.is_primary:
            claim["primary"] = True
        return claim


class ClientProfile(models.Model):
    """What Argonauth adds to an allauth client: which system it speaks for, and what it may see."""

    client = models.OneToOneField(Client, on_delete=models.CASCADE, primary_key=True, related_name="argonauth")
    # The one system this app may assert links for through the Link API.
    # Blank: it may not assert any.
    system = models.CharField(max_length=16, choices=SYSTEM_CHOICES, blank=True)
    # {"gemp": "all"} or {"tlhh": "all", "cc": "all", "gemp": "primary"}
    visible_systems = models.JSONField(default=dict, blank=True)
    # Which of the Council's sites this app is (settings.NOTIFY_SITES), so that a sign-in to
    # it counts as a sign-in to that site (accounts.KnownToSite), and a link in the system it
    # speaks for makes that site know the account. Several clients may share
    # one site (a dev and a live one). Blank: an app that is none of them, like the
    # reference client; signing in to it tells no site anything.
    site = models.CharField(max_length=20, blank=True)

    def clean(self):
        from django.core.exceptions import ValidationError

        if not isinstance(self.visible_systems, dict):
            raise ValidationError({"visible_systems": "Must be an object of system: all|primary"})
        for system, mode in self.visible_systems.items():
            if system not in SYSTEMS or mode not in (VISIBLE_ALL, VISIBLE_PRIMARY):
                raise ValidationError({"visible_systems": f"Not understood: {system}: {mode}"})
        if self.site and self.site not in settings.NOTIFY_SITES:
            raise ValidationError({"site": f"Not one of the sites: {', '.join(settings.NOTIFY_SITES)}"})

    def __str__(self):
        return self.client_id


class LinkEvent(models.Model):
    """Every attempt to make or look up a link, whatever the outcome. Never edited."""

    at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=16)  # assert, lookup, admin
    outcome = models.CharField(max_length=32)
    actor = models.CharField(max_length=120, blank=True, help_text="Client ID Or Admin")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    system = models.CharField(max_length=16, blank=True)
    external_id = models.CharField(max_length=64, blank=True)
    external_name = models.CharField(max_length=100, blank=True)
    # The proof asserted; for an admin's unlink, the reason given
    proof = models.CharField(max_length=100, blank=True)
    ip = models.CharField(max_length=45, blank=True)

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.action} {self.outcome} {self.system}:{self.external_id}"
