from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import path

from . import two_factor
from .models import AccountEvent, ReservedName, User


class RemoveTwoFactorForm(forms.Form):
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3, "cols": 60}),
        max_length=200,
        help_text="What you checked and how the person proved who they are. Kept in the account log.",
    )


@admin.register(User)
class ArgonauthUserAdmin(UserAdmin):
    list_display = ("username", "display_name", "email", "is_active", "is_staff", "date_joined")
    search_fields = ("username", "display_name", "email", "emailaddress__email", "id", "links__external_name")
    readonly_fields = ("id", "date_joined", "last_login", "username_changed_at", "erased_at", "two_factor")
    fieldsets = (
        (None, {"fields": ("id", "username", "display_name", "email", "language", "password", "two_factor")}),
        ("Access", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("date_joined", "last_login", "username_changed_at", "erased_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "display_name", "email", "password1", "password2")}),
    )
    change_form_template = "admin/accounts/user/change_form.html"

    @admin.display(description="Two-factor sign-in")
    def two_factor(self, obj):
        return "On" if two_factor.is_on(obj) else "Off"

    def get_search_results(self, request, queryset, search_term):
        # Searching through emails and links joins tables: one row per person all the same
        queryset, _ = super().get_search_results(request, queryset, search_term)
        return queryset, True

    def get_urls(self):
        return [
            path(
                "<path:object_id>/remove-two-factor/",
                self.admin_site.admin_view(self.remove_two_factor),
                name="accounts_user_remove_two_factor",
            ),
        ] + super().get_urls()

    def change_view(self, request, object_id, form_url="", extra_context=None):
        user = self.get_object(request, object_id)
        extra_context = {**(extra_context or {}), "two_factor_on": bool(user and two_factor.is_on(user))}
        return super().change_view(request, object_id, form_url, extra_context)

    def remove_two_factor(self, request, object_id):
        """Someone has lost their authenticator and recovery codes. Never without a reason."""
        user = self.get_object(request, object_id)
        if user is None or not self.has_change_permission(request, user):
            raise PermissionDenied
        back = redirect("admin:accounts_user_change", user.pk)
        if not two_factor.is_on(user):
            self.message_user(request, f"{user.username} has no two-factor sign-in to remove.", messages.WARNING)
            return back
        form = RemoveTwoFactorForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            reason = form.cleaned_data["reason"].strip()
            two_factor.remove(user, f"admin:{request.user.username}", reason)
            self.log_change(request, user, f"Removed two-factor sign-in. Reason: {reason}")
            self.message_user(
                request, f"Two-factor sign-in removed from {user.username}. They have been emailed.", messages.SUCCESS
            )
            return back
        return render(
            request,
            "admin/accounts/user/remove_two_factor.html",
            {**self.admin_site.each_context(request), "opts": self.model._meta, "original": user, "form": form,
             "title": f"Remove two-factor sign-in from {user.username}"},
        )


@admin.register(ReservedName)
class ReservedNameAdmin(admin.ModelAdmin):
    list_display = ("name", "source", "held_for", "expires_at")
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
