from django import forms
from django.apps import apps
from django.contrib import admin, messages
from django.contrib.auth.models import Group
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied, ValidationError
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

from . import admin_actions, two_factor
from .events import record
from .models import AccountEvent, ReservedName, User
from .validators import USERNAME_HINT, USERNAME_MAX_LENGTH, username_validators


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
apps.get_app_config("account").verbose_name = _("Email Addresses")
apps.get_app_config("socialaccount").verbose_name = _("Connected Logins")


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


def _reason(help_text):
    return forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3, "cols": 60}), max_length=200, help_text=help_text
    )


class RemoveTwoFactorForm(forms.Form):
    reason = _reason("What you checked and how the person proved who they are. Kept in the account log.")


class ReplaceEmailForm(forms.Form):
    email = forms.EmailField(label="New Email Address", help_text="Their new address. It is marked verified on your word.")
    reason = _reason("Why, what you checked, and how the person proved who they are. Kept in the account log.")


class RemoveLoginForm(forms.Form):
    account = forms.ModelChoiceField(queryset=None, label="Connected Login", empty_label=None)
    reason = _reason("Why it is being removed, and who asked. Kept in the account log.")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        from allauth.socialaccount.models import SocialAccount

        self.fields["account"].queryset = SocialAccount.objects.filter(user=user).order_by("pk")
        self.fields["account"].label_from_instance = lambda a: f"{admin_actions.provider_name(a)} ({a.uid})"


class ChangeUsernameForm(forms.Form):
    username = forms.CharField(
        label="New Username", max_length=USERNAME_MAX_LENGTH, validators=username_validators, help_text=USERNAME_HINT
    )
    reason = _reason("Why the name is being changed, and who asked. Kept in the account log.")


def _described(form):
    """The fields an admin changed on the user form, old and new, for the account log."""
    parts = []
    for name in form.changed_data:
        old, new = form.initial.get(name), form.cleaned_data.get(name)
        if name in ("groups", "user_permissions"):
            old = ", ".join(sorted(str(o) for o in (old or []))) or "none"
            new = ", ".join(sorted(str(o) for o in (new or []))) or "none"
        parts.append(f"{name}: {old} -> {new}")
    return "; ".join(parts)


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
        (_("Groups And Permissions"), {"classes": ("collapse",), "fields": ("groups", "user_permissions")}),
        (_("Dates"), {"fields": ("date_joined", "last_login", "username_changed_at", "erased_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("username", "display_name", "email", "password1", "password2")}),
    )
    change_form_template = "admin/accounts/user/change_form.html"

    @admin.display(description="Two-factor sign-in")
    def two_factor(self, obj):
        return "On" if two_factor.is_on(obj) else "Off"

    def get_readonly_fields(self, request, obj=None):
        # A rename goes through Change Username, which takes a reason, holds the old
        # name and tells the person (audit N-RC-02). The box is only for a new account.
        fields = super().get_readonly_fields(request, obj)
        return (*fields, "username") if obj is not None else fields

    def save_related(self, request, form, formsets, change):
        """Whatever an admin changes on this form is in the account log with their name
        (Ketura, 2026-11-24). After the groups and permissions are saved, so that they
        are in it too."""
        super().save_related(request, form, formsets, change)
        by = f"admin:{request.user.username}"
        if not change:
            record(form.instance, "created_by_admin", by, request=request)
        elif form.changed_data:
            record(form.instance, "changed_by_admin", f"{by}: {_described(form)}", request=request)

    def get_deleted_objects(self, objs, request):
        """An account with links is not deleted from here: the links would go with it,
        and with them the promise that nobody else can claim those old accounts (audit
        D-09). Each link is listed as what is in the way; unlinking one, with a reason,
        is in the link log. The deletion itself is in the admin's own history."""
        deleted, counts, perms_needed, protected = super().get_deleted_objects(objs, request)
        from links.models import Link

        for link in Link.objects.filter(user__in=list(objs)).select_related("user"):
            protected.append(
                f"Link {link} of {link.user.username}: unlink it first (Their Links, then Delete, with a reason)"
            )
        return deleted, counts, perms_needed, protected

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
                # Set, or switched off: recorded and worded as whichever it was (N-RC-03)
                admin_actions.password_form_used(user, f"admin:{request.user.username}", request)
        return response

    def get_urls(self):
        def page(suffix, view, name):
            return path(f"<path:object_id>/{suffix}/", self.admin_site.admin_view(view), name=f"accounts_user_{name}")

        return [
            page("remove-two-factor", self.remove_two_factor, "remove_two_factor"),
            page("replace-email", self.replace_email, "replace_email"),
            page("remove-login", self.remove_login, "remove_login"),
            page("change-username", self.change_username, "change_username"),
        ] + super().get_urls()

    def change_view(self, request, object_id, form_url="", extra_context=None):
        user = self.get_object(request, object_id)
        extra_context = {
            **(extra_context or {}),
            "two_factor_on": bool(user and two_factor.is_on(user)),
            "has_logins": bool(user and user.socialaccount_set.exists()),
        }
        return super().change_view(request, object_id, form_url, extra_context)

    def _action(self, request, object_id, *, form_class, template, button, act, done, refuse=None, form_kwargs=None):
        """One action on an account (Remove Two-Factor and its siblings): the account is
        found, the form asks for what is needed and a reason, `act(user, form, by, reason)`
        does it (a ValidationError is shown on the form, and nothing is changed), and the
        admin's own history records it with the reason. `refuse(user)` gives a sentence
        when the action does not apply to this account."""
        user = self.get_object(request, object_id)
        if user is None or not self.has_change_permission(request, user):
            raise PermissionDenied
        back = redirect("admin:accounts_user_change", user.pk)
        why_not = f"{user.username} has been erased." if user.erased_at else (refuse(user) if refuse else None)
        if why_not:
            self.message_user(request, why_not, messages.WARNING)
            return back
        form = form_class(request.POST or None, **(form_kwargs(user) if form_kwargs else {}))
        if request.method == "POST" and form.is_valid():
            reason = form.cleaned_data["reason"].strip()
            try:
                act(user, form, f"admin:{request.user.username}", reason)
            except ValidationError as e:
                form.add_error(None, e)
            else:
                self.log_change(request, user, f"{button}. Reason: {reason}")
                self.message_user(request, done(user), messages.SUCCESS)
                return back
        return render(
            request,
            template,
            {**self.admin_site.each_context(request), "opts": self.model._meta, "original": user, "form": form,
             "button": button, "title": f"{button}: {user.username}",
             "addresses": user.emailaddress_set.order_by("-primary", "email")},
        )

    def remove_two_factor(self, request, object_id):
        """Someone has lost their authenticator and recovery codes. Never without a reason."""
        return self._action(
            request, object_id, form_class=RemoveTwoFactorForm, template="admin/accounts/user/remove_two_factor.html",
            button="Remove Two-Factor",
            refuse=lambda user: None if two_factor.is_on(user) else f"{user.username} has no two-factor sign-in to remove.",
            act=lambda user, form, by, reason: two_factor.remove(user, by, reason),
            done=lambda user: f"Two-factor sign-in removed from {user.username}. They have been emailed.",
        )

    def replace_email(self, request, object_id):
        """Someone's mailbox is gone (audit S-12)."""
        return self._action(
            request, object_id, form_class=ReplaceEmailForm, template="admin/accounts/user/replace_email.html",
            button="Replace Email Address",
            act=lambda user, form, by, reason: admin_actions.replace_email(user, form.cleaned_data["email"], by, reason),
            done=lambda user: f"{user.username}'s address is now {user.email}. The old and new addresses have been emailed.",
        )

    def remove_login(self, request, object_id):
        """A connected login was hijacked, or is unwanted (audit S-12)."""
        return self._action(
            request, object_id, form_class=RemoveLoginForm, template="admin/accounts/user/remove_login.html",
            button="Remove Connected Login", form_kwargs=lambda user: {"user": user},
            refuse=lambda user: None if user.socialaccount_set.exists() else f"{user.username} has no connected login.",
            act=lambda user, form, by, reason: admin_actions.remove_connected_login(user, form.cleaned_data["account"], by, reason),
            done=lambda user: f"Connected login removed from {user.username}. They have been emailed.",
        )

    def change_username(self, request, object_id):
        """Renaming someone from the admin (audit N-RC-02)."""
        return self._action(
            request, object_id, form_class=ChangeUsernameForm, template="admin/accounts/user/change_username.html",
            button="Change Username",
            act=lambda user, form, by, reason: admin_actions.change_username(user, form.cleaned_data["username"], by, reason),
            done=lambda user: f"The username is now {user.username}; the old one is held. They have been emailed.",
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
