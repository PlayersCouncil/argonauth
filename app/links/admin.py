from django import forms
from django.contrib import admin, messages
from django.http import QueryDict
from django.shortcuts import redirect

from accounts.events import record

from . import services
from .models import ClientProfile, Link, LinkEvent
from .systems import ADMIN, SYSTEMS


class ReadOnly(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class AdminLinkForm(forms.ModelForm):
    """An admin vouching that an old account is this person's (proof: admin)."""

    reason = forms.CharField(
        max_length=90,
        help_text="What you checked: how this person showed the old account is theirs. Kept in the link log.",
    )

    class Meta:
        model = Link
        fields = ["user", "system", "external_id", "external_name"]
        help_texts = {
            "external_id": "The old account's own permanent ID (Gemp: the player.id shown on Gemp's admin page). Never its name.",
            "external_name": "Its name there, as people know it.",
        }

    def clean(self):
        cleaned = super().clean()
        system, external_id = cleaned.get("system"), cleaned.get("external_id")
        if system and external_id and not SYSTEMS[system].is_an_id(external_id):
            self.add_error("external_id", "Not an ID in its plain form (for Gemp, the wiki and the forum: digits only, no leading zero).")
        return cleaned


@admin.register(Link)
class LinkAdmin(admin.ModelAdmin):
    """Links are made by apps through the Link API. Here an admin can make one
    on their own authority, or remove one with a reason (decision D7: users
    cannot unlink). A link is never edited: unlink and link again."""

    list_display = ("system", "external_name", "external_id", "user", "proof", "is_primary", "linked_at", "linked_by")
    list_filter = ("system", "proof")
    search_fields = ("external_name", "external_id", "user__username", "user__email", "user__id")
    form = AdminLinkForm
    autocomplete_fields = ["user"]
    actions = None  # no bulk delete: every unlink carries its own reason
    delete_confirmation_template = "admin/links/link/delete_confirmation.html"

    def has_change_permission(self, request, obj=None):
        return False

    def _actor(self, request):
        return f"admin:{request.user.username}"

    def save_model(self, request, obj, form, change):
        result = services.create_link(
            user=obj.user, system=obj.system, external_id=obj.external_id, external_name=obj.external_name,
            proof=ADMIN, linked_by=self._actor(request), by_admin=True,
        )
        services.record(
            "admin", result.outcome, actor=self._actor(request), user=obj.user, system=obj.system,
            external_id=obj.external_id, external_name=obj.external_name,
            proof=f"{ADMIN}: {form.cleaned_data['reason'].strip()}"[:100],
        )
        if result.outcome == services.CREATED:
            obj.pk = result.link.pk
            # On the account too, with who did it (Ketura, 2026-11-24)
            record(obj.user, "link_added_by_admin", f"{self._actor(request)}: {result.link}. Reason: {form.cleaned_data['reason'].strip()}", request)
            return
        obj.pk = result.link.pk if result.link else None
        level, text = {
            services.EXISTS: (messages.WARNING, "That account was already linked to this person; nothing changed."),
            services.CONFLICT: (
                messages.ERROR,
                f"NOT linked: that account already belongs to {result.link.user if result.link else 'someone else'}. "
                "Unlink it there first.",
            ),
            services.OVER_LIMIT: (messages.ERROR, "NOT linked: this person already has the most links allowed for that system."),
        }[result.outcome]
        self.message_user(request, text, level)

    def log_addition(self, request, obj, message):
        if obj.pk:
            return super().log_addition(request, obj, message)

    def response_add(self, request, obj, post_url_continue=None):
        if not obj.pk:
            return redirect("admin:links_link_changelist")
        return super().response_add(request, obj, post_url_continue)

    def delete_view(self, request, object_id, extra_context=None):
        if request.method == "POST" and not request.POST.get("reason", "").strip():
            # Show the confirmation again, asking for the reason. The admin treats any
            # non-empty POST as "confirmed", so the POST data has to go, not just the method.
            request.method = "GET"
            request.POST = QueryDict()
            extra_context = {**(extra_context or {}), "reason_missing": True}
        return super().delete_view(request, object_id, extra_context)

    def response_delete(self, request, obj_display, obj_id):
        super().response_delete(request, obj_display, obj_id)  # for its "deleted" message
        # Back to the list (the admin would go to its front page, as links cannot be edited)
        return redirect("admin:links_link_changelist")

    def delete_model(self, request, obj):
        services.record(
            "admin", "unlinked", actor=self._actor(request), user=obj.user, system=obj.system,
            external_id=obj.external_id, external_name=obj.external_name,
            proof=request.POST.get("reason", "").strip()[:100],
        )
        user, system = obj.user, obj.system
        record(user, "link_removed_by_admin", f"{self._actor(request)}: {obj}. Reason: {request.POST.get('reason', '').strip()}", request)
        # The account's row is held while the primary passes on, as when a link is made,
        # so that two unlinks at once cannot leave two primaries or none (audit D-11)
        type(user).objects.select_for_update().get(pk=user.pk)
        was_primary = Link.objects.filter(pk=obj.pk, is_primary=True).exists()  # as it is now, under the hold
        super().delete_model(request, obj)
        if was_primary:
            # The oldest remaining link in that system becomes the primary
            heir = Link.objects.filter(user=user, system=system).order_by("linked_at", "pk").first()
            if heir:
                heir.is_primary = True
                heir.save(update_fields=["is_primary"])


@admin.register(LinkEvent)
class LinkEventAdmin(ReadOnly):
    """Every attempt to make, look up or remove a link. Filter by outcome
    "conflict" to see accounts that two people have tried to claim."""

    list_display = ("at", "action", "outcome", "actor", "user", "system", "external_name", "external_id", "detail", "ip")
    list_filter = ("action", "outcome", "system")
    search_fields = ("external_name", "external_id", "actor", "user__username")

    @admin.display(description="Proof / reason")
    def detail(self, obj):
        return obj.proof


@admin.register(ClientProfile)
class ClientProfileAdmin(ReadOnly):
    # Clients are made and changed by `manage.py client` only
    list_display = ("client", "system", "visible_systems")
