from django import forms
from django.utils.translation import gettext_lazy as _

from .models import User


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

    def clean_username(self):
        username = self.cleaned_data["username"]
        # Unique ignoring case on every database, not only where the collation does it
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(User._meta.get_field("username").error_messages["unique"])
        return username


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
