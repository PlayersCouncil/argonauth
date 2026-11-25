from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.http import Http404
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from allauth.account import views as allauth_account
from allauth.account.adapter import get_adapter
from allauth.account.internal.flows import login as login_flow
from allauth.account.models import Login
from allauth.socialaccount.models import SocialAccount, SocialLogin

from argonauth.ratelimit import address_key, allow, client_ip

from . import codes, connect_existing, username_requests, verification
from .forms import ConnectCodeForm, ConnectPasswordForm, ProfileForm, UsernameRequestForm

CODE_PURPOSE = "connect-existing"


@login_required
def profile(request):
    """Account home: the fields allauth has no page of its own for."""
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        translation.activate(user.language)  # the confirmation is in the language just chosen
        messages.success(request, _("Profile saved."))
        return redirect("profile")
    return render(
        request, "accounts/profile.html", {"form": form, "username_request": username_requests.pending_for(request.user)}
    )


@login_required
def username_request(request):
    """Ask an admin for a different username: the name wanted, and why."""
    pending = username_requests.pending_for(request.user)
    if pending:
        if request.method == "POST" and request.POST.get("action") == "withdraw":
            username_requests.withdraw(pending, request.user)
            messages.success(request, _("Request withdrawn."))
            return redirect("profile")
        return render(request, "accounts/username_request.html", {"pending": pending})

    form = UsernameRequestForm(request.POST or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        # Each request emails every admin, so there is a ceiling on them
        if not allow("username-request", request.user.pk, 3, 24 * 60 * 60):
            messages.error(request, _("You've asked several times today. Try again tomorrow."))
            return redirect("username_request")
        username_requests.request_change(request.user, form.cleaned_data["username"], form.cleaned_data["reason"])
        messages.success(request, _("Request sent. An admin will look at it, and you'll get an email either way."))
        return redirect("profile")
    return render(
        request,
        "accounts/username_request.html",
        {"form": form, "last_decision": username_requests.last_decision(request.user)},
    )


def privacy(request):
    return render(request, "pages/privacy.html")


def _sign_in(request, user, pending, method):
    """An ordinary sign-in of `user` (two-step included). The held login is
    connected when it completes: see connect_existing.connect_held_login."""
    sociallogin = SocialLogin.deserialize(pending["sociallogin"])
    login = Login(user=user, email=pending["email"], redirect_url=sociallogin.get_redirect_url(request))
    login_flow.record_authentication(request, user, method=method, email=pending["email"])
    return login_flow.perform_login(request, login)


@never_cache
@sensitive_post_parameters("password")
def connect_existing_view(request):
    """ "You already have an account with this address. Prove it's yours to connect <provider>." """
    pending = connect_existing.get_pending(request)
    if request.user.is_authenticated or not pending:
        codes.discard(request, CODE_PURPOSE)
        return redirect("account_login")
    user = get_user_model().objects.filter(pk=pending["user"], is_active=True).first()
    if user is None:
        connect_existing.discard(request)
        return redirect("account_login")

    # A code is good for this held login and this account only (accounts/codes.py)
    held = f"{pending['user']}:{pending['at']}"
    password_form = ConnectPasswordForm(prefix="pw")
    code_form = ConnectCodeForm(prefix="code")
    action = request.POST.get("action") if request.method == "POST" else None

    if action == "cancel":
        connect_existing.discard(request)
        codes.discard(request, CODE_PURPOSE)
        return redirect("account_login")

    if action == "password" and user.has_usable_password():
        password_form = ConnectPasswordForm(request.POST, prefix="pw")
        if password_form.is_valid():
            adapter = get_adapter(request)
            try:
                # Counts against the same limit as failed tries on the sign-in page
                found = adapter.authenticate(
                    request, email=pending["email"], password=password_form.cleaned_data["password"]
                )
            except ValidationError as e:  # allauth's "too many failed tries"
                password_form.add_error(None, e.messages)
                found = None
            else:
                if found is None or found.pk != user.pk:
                    password_form.add_error("password", _("That isn't the password for this account."))
                    found = None
            if found is not None:
                return _sign_in(request, user, pending, "password")

    elif action == "send_code":
        if allow("connect-code", user.pk, 3, 3600) and allow("connect-code-ip", address_key(client_ip(request)), 10, 3600):
            code = codes.issue(request, CODE_PURPOSE, held)
            with translation.override(user.language):
                send_mail(
                    settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + _("Your Code To Connect %(provider)s") % pending,
                    render_to_string(
                        "account/email/connect_existing_code.txt", {"code": code, **pending}, request=request
                    ),
                    None,
                    [pending["email"]],
                )
            messages.info(request, _("We've emailed a code to %(email)s.") % pending)
        else:
            messages.error(request, _("Too many codes have been sent. Wait an hour, or use another way."))
        return redirect("connect_existing")

    elif action == "code":
        code_form = ConnectCodeForm(request.POST, prefix="code")
        if code_form.is_valid():
            if codes.check(request, CODE_PURPOSE, code_form.cleaned_data["code"], held):
                return _sign_in(request, user, pending, "code")
            if codes.pending(request, CODE_PURPOSE, held):
                code_form.add_error("code", _("That isn't the code we sent. Check the email and try again."))
            else:
                messages.error(request, _("That code has expired or been tried too often. Send a new one."))
                return redirect("connect_existing")

    other_logins = sorted(
        {a.get_provider().name: a.provider for a in SocialAccount.objects.filter(user=user)}.items()
    )
    return render(
        request,
        "account/connect_existing.html",
        {
            "pending": pending,
            "has_password": user.has_usable_password(),
            "password_form": password_form,
            "code_form": code_form,
            "code_pending": codes.pending(request, CODE_PURPOSE, held),
            "other_logins": other_logins,
            # Where the held login was heading (an app's sign-in request, say), so that
            # the "sign in with another login" route ends up there too
            "next_url": SocialLogin.deserialize(pending["sociallogin"]).state.get("next", ""),
        },
    )


def _verified_on_another_device(request):
    """The link was opened somewhere else while this tab sat waiting: nothing is left to
    wait for here, so on to the sign-in page (and from there to wherever they were going)."""
    url = verification.sign_in_url(request)
    request.session.pop(verification.SESSION_KEY, None)
    messages.success(request, _("Your email address is verified. Sign in to carry on."))
    return redirect(url)


def verification_sent(request):
    """allauth's "we have sent you an email" page, with a Send Again button on it."""
    if verification.verified_elsewhere(request):
        return _verified_on_another_device(request)
    if request.user.is_authenticated and not verification.waiting(request):
        # Reached with Back after confirming: there is nothing left to wait for
        return redirect(settings.LOGIN_REDIRECT_URL)
    return render(
        request,
        "account/verification_sent.html",
        {"waiting": verification.waiting(request), "sign_in_url": verification.sign_in_url(request)},
    )


@require_POST
def verification_send_again(request):
    if verification.verified_elsewhere(request):
        return _verified_on_another_device(request)
    email = verification.send_again(request)
    if email:
        # The same words whether or not anything went out (see accounts/verification.py)
        messages.info(request, _("Verification email sent again to %(email)s.") % {"email": email})
    return redirect("account_email_verification_sent")


@require_POST
def verification_code(request):
    """The code box on the waiting page (accounts/verification.py)."""
    if verification.verified_elsewhere(request):
        return _verified_on_another_device(request)
    response, error = verification.enter_code(request, request.POST.get("code", ""))
    if response is not None:
        return response
    messages.error(request, error)
    return redirect("account_email_verification_sent")


def reauthentication_code(view):
    """allauth's two "send me a code instead of my password" pages, for accounts that have
    no password only (accounts/adapter.py, get_reauthentication_methods). For anyone else
    they do not exist."""

    @wraps(view)
    def guarded(request, *args, **kwargs):
        if request.user.is_authenticated and request.user.has_usable_password():
            raise Http404
        return view(request, *args, **kwargs)

    return guarded


def not_offered(request, *args, **kwargs):
    """For an address allauth routes that Argonauth does not use (argonauth/urls.py)."""
    raise Http404


def csrf_failure(request, reason=""):
    """settings.CSRF_FAILURE_VIEW: a form sent from a page that had gone out of date.

    Django's own answer is a bare English page. The usual cause here is two tabs: each
    app sends its own tab to the sign-in page, the person signs in in one, and the
    other's form is then stale. So: someone who sent a sign-in form and IS signed in
    simply carries on to where that form was going. Anyone else gets a page in the
    site's own clothes with a link that opens the same page afresh.
    """
    from allauth.account.utils import get_next_redirect_url

    if request.user.is_authenticated and request.path == reverse("account_login"):
        return redirect(get_next_redirect_url(request) or "profile")
    return render(request, "403_csrf.html", {"again": request.get_full_path()}, status=403)


class ConfirmEmail(allauth_account.ConfirmEmailView):
    """allauth's page for a verification link, with two differences.

    Opening the link changes nothing. allauth signed out whoever was signed in as soon
    as the link was opened, before anything was confirmed (audit R-22); the page now says
    who is signed in and that confirming will sign them out, and that happens only when
    the button is pressed.

    Only the person the account belongs to can confirm. Anyone can register with
    someone else's address, and the owner of the mailbox then receives a genuine link
    that would confirm their address onto the stranger's account (re-check S-03). So the
    button works by itself only in a browser that has shown it belongs to the account:
    the one that registered (or gave the account's password at sign-in and was sent
    here), or one signed in to the account. Anywhere else the page asks for the
    account's password first, which the owner of the mailbox does not have unless the
    account is theirs. An account with no password (made with a provider) is asked to
    sign in first. The emailed code, typed in the registering browser, needs none of
    this (accounts/verification.py)."""

    def get(self, *args, **kwargs):
        self.pressed = False
        return super().get(*args, **kwargs)

    def post(self, *args, **kwargs):
        self.pressed = True
        try:
            confirmation = self.get_object()
        except Http404:
            return super().post(*args, **kwargs)  # allauth's own answer for a dead link
        if not self._belongs_here(confirmation):
            error = self._prove(confirmation.email_address.user)
            if error:
                self.object = confirmation
                return self.render_to_response(self.get_context_data(proof_error=error))
        return super().post(*args, **kwargs)

    def _belongs_here(self, confirmation):
        owner = confirmation.email_address.user_id
        user = self.request.user
        if user.is_authenticated:
            return user.pk == owner
        waiting = self.request.session.get(verification.SESSION_KEY) or {}
        return waiting.get("user") == str(owner)

    def _prove(self, owner):
        """Check the password sent with the form. Returns the sentence to show, or None if it was right."""
        form = ConnectPasswordForm(self.request.POST)
        if not owner.has_usable_password() or not form.is_valid():
            return _("Enter the account's password to confirm this address.")
        try:
            # Counted and slowed exactly as wrong passwords at sign-in are
            found = get_adapter(self.request).authenticate(
                self.request, username=owner.get_username(), password=form.cleaned_data["password"]
            )
        except ValidationError as refused:
            return refused.messages[0]
        if found is None or found.pk != owner.pk:
            return _("That isn't the password for this account.")
        return None

    def logout_other_user(self, confirmation):
        if self.pressed:
            super().logout_other_user(confirmation)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        if self.object and user.is_authenticated and user.pk != self.object.email_address.user_id:
            context["signed_in_as_another"] = user.username
        if self.object and not self._belongs_here(self.object):
            owner = self.object.email_address.user
            context["proof"] = "password" if owner.has_usable_password() else "sign_in"
            context["proof_form"] = ConnectPasswordForm()
            context["sign_in_url"] = f"{reverse('account_login')}?{urlencode({'next': self.request.path})}"
        return context
