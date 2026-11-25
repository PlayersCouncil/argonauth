from django import forms
from django.conf import settings
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _

from .models import User
from .reserved import check_username_available
from .validators import USERNAME_HINT, USERNAME_MAX_LENGTH, display_name_validators, tidy_spaces, username_validators


class DisplayNameField(forms.CharField):
    """The box a display name is typed into, wherever there is one (sign-up, Profile, the
    admin). The spacing is put right before anything is checked: two spaces together, or a
    space from another keyboard, are a slip of the thumb, not something to refuse."""

    def to_python(self, value):
        return tidy_spaces(super().to_python(value))


class SignupExtras(forms.Form):
    """Extra fields on every sign-up form (password and social alike)."""

    display_name = DisplayNameField(
        max_length=40,
        validators=display_name_validators,
        label=_("Display Name"),
        help_text=_("What other players see. It doesn't have to be unique, and you can change it."),
    )

    def signup(self, request, user):
        user.display_name = self.cleaned_data["display_name"]
        user.save(update_fields=["display_name"])


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["display_name", "username", "language"]
        field_classes = {"display_name": DisplayNameField}
        help_texts = {
            "display_name": _("What other players see. It doesn't have to be unique."),
            "username": _("You sign in with this. To change it, ask an admin with Request Username Change."),
            "language": _("For this site and for emails from it. Other Council sites are told your choice."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Shown, not editable: a disabled field ignores whatever is posted for it.
        # A change is asked for (username_requests) and made by an admin.
        if not self.instance.is_staff:
            # DevLang (dev machines only) is offered to admins only
            self.fields["language"].choices = [c for c in self.fields["language"].choices if c[0] != settings.DEVLANG]
        # Each language is named in itself: not something to translate
        self.fields["language"].widget.attrs["translate"] = "no"
        self.fields["username"].disabled = True
        # Drawn beside the field by snippets/field.html
        self.fields["username"].aside = {"url": reverse_lazy("username_request"), "label": _("Request Username Change")}


class UsernameRequestForm(forms.Form):
    username = forms.CharField(
        label=_("New Username"),
        max_length=USERNAME_MAX_LENGTH,
        validators=username_validators,
        help_text=USERNAME_HINT,
        widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "none", "spellcheck": "false"}),
    )
    reason = forms.CharField(
        label=_("Why You'd Like To Change"),
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("An admin reads this and decides. A sentence is enough."),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_username(self):
        username = self.cleaned_data["username"]
        if username == self.user.username:
            raise forms.ValidationError(_("That is your username already."))
        check_username_available(username, self.user)
        return username


class ConnectPasswordForm(forms.Form):
    password = forms.CharField(
        label=_("Password"), strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"})
    )


class ConnectCodeForm(forms.Form):
    code = forms.CharField(
        label=_("Code From The Email"),
        max_length=12,
        widget=forms.TextInput(attrs={"autocomplete": "one-time-code", "inputmode": "numeric"}),
    )
