from django import forms
from django.conf import settings
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _


from .models import User
from .reserved import check_username_available, hold_previous_username, next_username_change


class SignupExtras(forms.Form):
    """Extra fields on every sign-up form (password and social alike)."""

    display_name = forms.CharField(
        max_length=40,
        label=_("Display name"),
        help_text=_("What other players see. It doesn't have to be unique, and you can change it."),
    )

    def signup(self, request, user):
        user.display_name = self.cleaned_data["display_name"]
        user.save(update_fields=["display_name"])


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["display_name", "username", "language"]
        help_texts = {
            "display_name": _("What other players see. It doesn't have to be unique."),
            "username": _("Your handle: 3 to 30 letters, digits, underscores or hyphens. You can sign in with it."),
            "language": _("For this site and for emails from it. Other Council sites are told your choice."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._previous_username = self.instance.username
        if not settings.USERNAME_CHANGES_ALLOWED:
            # Shown, not editable: a disabled field ignores whatever is posted for it
            self.fields["username"].disabled = True
            self.fields["username"].help_text = _("You sign in with this. It can't be changed here.")
            return
        wait_until = next_username_change(self.instance)
        if wait_until:
            self.fields["username"].help_text = _(
                "You changed this recently. You can change it again on %(date)s."
            ) % {"date": date_format(wait_until, "j F Y")}

    def _username_changed(self, username):
        # A change of capitals only (frodo -> Frodo) is not a new name
        return username.lower() != self._previous_username.lower()

    def clean_username(self):
        username = self.cleaned_data["username"]
        if self._username_changed(username):
            wait_until = next_username_change(self.instance)
            if wait_until:
                raise forms.ValidationError(
                    _("You changed your username recently. You can change it again on %(date)s.")
                    % {"date": date_format(wait_until, "j F Y")}
                )
        check_username_available(username, self.instance)
        return username

    def save(self, commit=True):
        user = super().save(commit=False)
        changed = self._username_changed(user.username)
        if changed:
            user.username_changed_at = timezone.now()
        if commit:
            user.save()
            if changed:
                hold_previous_username(user, self._previous_username)
        return user


class ConnectPasswordForm(forms.Form):
    password = forms.CharField(
        label=_("Password"), strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )


class ConnectCodeForm(forms.Form):
    code = forms.CharField(
        label=_("Code from the email"),
        max_length=12,
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}),
    )
