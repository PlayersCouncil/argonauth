"""The pretend social provider's sign-in page, for local use and the browser tests.

allauth's own "dummy" provider asks for six things (an ID, an email, whether
it is verified, a phone number...). A real provider shows a username and a
password, so this does too. Whatever is typed is accepted:

    username "frodo"              -> provider account "frodo", email frodo@example.com
    username "someone@else.org"   -> that address as given

The password is not checked. Two extra form values exist for the tests and
are not offered on the page: `unverified=1` reports the address as not
verified, and `id` sets the provider's ID for the account apart from the name.

Routed only when ARGONAUTH_DUMMY_PROVIDER is on, which settings refuse
outside local mode.
"""
from django import forms
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache

from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.helpers import complete_social_login, render_authentication_error
from allauth.socialaccount.providers.base.constants import AuthError
from allauth.socialaccount.providers.dummy.provider import DummyProvider


class DevProviderForm(forms.Form):
    username = forms.CharField(label=_("Username"), max_length=100)
    password = forms.CharField(label=_("Password"), required=False, strip=False, widget=forms.PasswordInput)


@never_cache
def authenticate(request):
    state_id = request.GET.get("state")
    if not state_id:
        raise PermissionDenied()
    provider = get_adapter().get_provider(request, DummyProvider.id)
    if request.method == "POST" and request.POST.get("action") == "cancel":
        return render_authentication_error(
            request, provider, error=AuthError.CANCELLED, extra_context={"state_id": state_id}
        )
    form = DevProviderForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        username = form.cleaned_data["username"].strip()
        email = username if "@" in username else f"{username}@example.com"
        data = {
            # The provider's own ID for the account: the username, unless a test names one
            "id": request.POST.get("id") or username.lower(),
            "email": email.lower(),
            "email_verified": not request.POST.get("unverified"),
        }
        login = provider.sociallogin_from_response(request, data)
        login.state = provider.unstash_redirect_state(request, state_id)
        return complete_social_login(request, login)
    return render(request, "accounts/dev_provider.html", {"form": form})
