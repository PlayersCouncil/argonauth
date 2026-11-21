from django.contrib import admin

from .models import ClientProfile, Link, LinkEvent


@admin.register(Link)
class LinkAdmin(admin.ModelAdmin):
    # Read-only for now: admin linking and unlinking (with a reason, logged) is milestone 3
    list_display = ("system", "external_name", "external_id", "user", "proof", "is_primary", "linked_at", "linked_by")
    list_filter = ("system", "proof")
    search_fields = ("external_name", "external_id", "user__username", "user__email")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LinkEvent)
class LinkEventAdmin(admin.ModelAdmin):
    list_display = ("at", "action", "outcome", "actor", "user", "system", "external_name", "external_id", "ip")
    list_filter = ("action", "outcome", "system")
    search_fields = ("external_name", "external_id", "actor", "user__username")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ClientProfile)
class ClientProfileAdmin(admin.ModelAdmin):
    # Clients are made and changed by `manage.py client` only
    list_display = ("client", "system", "visible_systems")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
