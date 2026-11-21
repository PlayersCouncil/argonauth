from django import forms
from django.utils.translation import gettext_lazy as _

from .models import User


class SignupExtras(forms.Form):
    """Extra fields on every sign-up form (password and social alike)."""

    display_name = forms.CharField(
        max_length=40,
        label=_("Display name"),
        help_text=_("Shown to other players. Can be changed later."),
    )

    def signup(self, request, user):
        user.display_name = self.cleaned_data["display_name"]
        user.save(update_fields=["display_name"])


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["display_name", "username", "language"]

    def clean_username(self):
        username = self.cleaned_data["username"]
        # Unique ignoring case on every database, not only where the collation does it
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(User._meta.get_field("username").error_messages["unique"])
        return username
