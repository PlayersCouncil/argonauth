from django import forms
from django.apps import apps
from django.contrib import admin, messages
from django.contrib.auth.models import Group
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import path
from django.utils.translation import gettext_lazy as _

from allauth.account.admin import EmailAddressAdmin
from allauth.account.models import EmailAddress
from allauth.mfa import admin as _mfa_admin  # noqa: F401  (registers its pages now, so they can be taken out below)
from allauth.mfa.models import Authenticator
from allauth.socialaccount.admin import SocialAccountAdmin
from allauth.socialaccount.models import SocialAccount, SocialApp, SocialToken
from allauth.usersessions.admin import UserSessionAdmin
from allauth.usersessions.models import UserSession

from . import two_factor
from .events import record
from .models import AccountEvent, ReservedName, User


class LookOnly:
    """An admin page that shows and never changes."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# allauth registers its own tables as freely editable. From a web form an admin could
# read every person's authenticator secret, plant an authenticator, mark an address
# verified or attach a Discord login, with nothing in the account log and no word to the
# person (audit R-18). Authenticators are not shown at all (the account's page says
# whether two-factor is on, and has Remove Two-Factor); provider apps and tokens are not
# used; addresses, connected logins and sessions can be looked at.
for _model in (Authenticator, SocialApp, SocialToken, EmailAddress, SocialAccount, UserSession):
    if admin.site.is_registered(_model):
        admin.site.unregister(_model)

# Groups are not used: nothing here gives a group any meaning, so the dashboard does
# not offer them (audit U-50). A person's groups can still be seen on their page.
if admin.site.is_registered(Group):
    admin.site.unregister(Group)

# The dashboard heads each section with its app's name, and allauth calls its
# address book "Accounts", the same as ours (audit U-50). Plain names for what is
# in them, the same words the site uses.
apps.get_app_config("account").verbose_name = _("Email addresses")
apps.get_app_config("socialaccount").verbose_name = _("Connected logins")


@admin.register(EmailAddress)
class EmailAddresses(LookOnly, EmailAddressAdmin):
    actions = None


@admin.register(SocialAccount)
class ConnectedLogins(LookOnly, SocialAccountAdmin):
    actions = None
    exclude = ("extra_data",)


@admin.register(UserSession)
class Sessions(LookOnly, UserSessionAdmin):
    actions = None
    exclude = ("session_key",)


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
    # "email" is a copy of the account's primary address, kept by allauth: changing it
    # here would change nothing that matters and mislead whoever looked next
    readonly_fields = ("id", "email", "date_joined", "last_login", "username_changed_at", "erased_at", "two_factor")
    # On a phone (audit M-15): Active comes before the password, and the long group and
    # permission pickers, which nothing here uses, are folded away, so disabling an
    # account is a short scroll from Active to Save.
    fieldsets = (
        (None, {"fields": ("id", "username", "display_name", "email", "language", "two_factor")}),
        (_("Access"), {"fields": ("is_active", "is_staff", "is_superuser")}),
        (_("Password"), {"fields": ("password",)}),
        (_("Groups and permissions"), {"classes": ("collapse",), "fields": ("groups", "user_permissions")}),
        (_("Dates"), {"fields": ("date_joined", "last_login", "username_changed_at", "erased_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "display_name", "email", "password1", "password2")}),
    )
    change_form_template = "admin/accounts/user/change_form.html"

    @admin.display(description="Two-factor sign-in")
    def two_factor(self, obj):
        return "On" if two_factor.is_on(obj) else "Off"

    def get_search_results(self, request, queryset, search_term):
        # Searching through emails and links joins tables: one row per person all the same.
        # Addresses are stored in lower case and compared exactly (migration 0009), so an
        # address typed with capitals is looked for in lower case.
        if "@" in search_term:
            search_term = search_term.lower()
        queryset, _ = super().get_search_results(request, queryset, search_term)
        return queryset, True

    def user_change_password(self, request, id, form_url=""):
        """Django's "set this person's password" form, which said nothing to anyone. Now it
        is in the account log, with who did it, and the person is emailed."""
        user = self.get_object(request, id)
        before = user.password if user else None
        response = super().user_change_password(request, id, form_url)
        if user is not None and request.method == "POST":
            user.refresh_from_db()
            if user.password != before:
                record(user, "password_set_by_admin", f"admin:{request.user.username}", request=request)
                two_factor.tell(user, "Your password was changed by an admin", "account/email/password_set_by_admin.txt")
        return response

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
