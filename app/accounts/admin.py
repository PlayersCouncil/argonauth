from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import AccountEvent, ReservedName, User


@admin.register(User)
class ArgonauthUserAdmin(UserAdmin):
    list_display = ("username", "display_name", "email", "is_active", "is_staff", "date_joined")
    search_fields = ("username", "display_name", "email", "id")
    readonly_fields = ("id", "date_joined", "last_login", "username_changed_at", "erased_at")
    fieldsets = (
        (None, {"fields": ("id", "username", "display_name", "email", "language", "password")}),
        ("Access", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("date_joined", "last_login", "username_changed_at", "erased_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "display_name", "email", "password1", "password2")}),
    )


@admin.register(ReservedName)
class ReservedNameAdmin(admin.ModelAdmin):
    list_display = ("name", "source", "external_id", "held_for", "expires_at")
    list_filter = ("source",)
    search_fields = ("name",)


@admin.register(AccountEvent)
class AccountEventAdmin(admin.ModelAdmin):
    """Sign-ins and changes, per account. Read-only."""

    list_display = ("at", "user", "kind", "detail", "ip")
    list_filter = ("kind",)
    search_fields = ("user__username", "user__email", "user__id", "detail", "ip")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
