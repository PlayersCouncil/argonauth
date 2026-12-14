import re
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from argonauth.mailout import send_mail
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST
from django.views.i18n import set_language

from allauth.account import views as allauth_account
from allauth.account.adapter import get_adapter
from allauth.account.internal.flows import email_verification
from allauth.account.internal.flows import login as login_flow
from allauth.account.models import EmailAddress, EmailConfirmationHMAC, Login
from allauth.socialaccount.models import SocialAccount, SocialLogin

from argonauth.ratelimit import address_key, allow, client_ip

from . import codes, connect_existing, languages, password_wait, username_requests, verification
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


@require_POST
def choose_language(request):
    """The language picker in the header of every page. For this browser, by Django's own
    view: its cookie, and back to the page the choice was made on (`next`, if it is on this
    site). For someone signed in it is also a change to their account, the same one as the
    Language field of the profile: it is what they see wherever they sign in, the other
    Council sites are told, and the account log has it."""
    response = set_language(request)
    user, code = request.user, request.POST.get("language")
    if user.is_authenticated and code != user.language and code in dict(languages.offered(user)):
        user.language = code
        user.save(update_fields=["language"])
    return response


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
            except ValidationError as e:  # the wait on wrong passwords is running: not checked
                # Beside the box, with the password still in it, as at sign-in (U4-04)
                password_form.add_error("password", e.messages)
                password_wait.keep_typed(request, password_form)
                found = None
            else:
                if found is None or found.pk != user.pk:
                    password_form.add_error("password", password_wait.wrong(request, _("That isn't the password for this account.")))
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
            # The password button waits out a wait, counting down (argonauth.js; U4-04)
            "password_wait": password_wait.for_button(request),
            "other_logins": other_logins,
            # Where the held login was heading (an app's sign-in request, say), so that
            # the "sign in with another login" route ends up there too
            "next_url": SocialLogin.deserialize(pending["sociallogin"]).state.get("next", ""),
        },
    )


CODE_ERROR = "argonauth_verification_code_error"


def _back_to_own_link(request):
    """A sign-in that came from this account's own confirmation link, with the address not
    yet confirmed, ends here (allauth's "verify your email" step) rather than back at the
    link. That browser has now shown the account is its own (the password, or its provider
    sign-in), which is what the link asks for: so back to the link, where Confirm is now one
    press (M3-01, U3-03). The redirect for that one link only, of that account."""
    from allauth.account.internal.stagekit import unstash_login

    login = unstash_login(request, peek=True)
    state = request.session.get(verification.SESSION_KEY) or {}
    if login is None or login.user is None or not login.redirect_url or str(login.user.pk) != str(state.get("user")):
        return None
    match = ConfirmEmail.match_link(login.redirect_url)
    if match is None:
        return None
    confirmation = EmailConfirmationHMAC.from_key(match)
    if confirmation is None or confirmation.email_address.user_id != login.user.pk:
        return None
    return redirect(login.redirect_url)


@never_cache
def verification_sent(request):
    """allauth's "we have sent you an email" page, with a Send Again button on it."""
    if verification.verified_elsewhere(request):
        return verification.carry_on(request)
    back = _back_to_own_link(request)
    if back is not None:
        return back
    waiting = verification.waiting(request)
    if request.user.is_authenticated and not waiting:
        # Reached with Back after confirming: there is nothing left to wait for
        return redirect(settings.LOGIN_REDIRECT_URL)
    # A wrong code is said beside the box (and the box gets the cursor: argonauth.js), not
    # at the top of the page (U2-10, M2-05). Anything else the page says in place of the box.
    code_error = request.session.pop(CODE_ERROR, None)
    if isinstance(code_error, str):  # kept by a session from before the code was kept too
        code_error = {"error": code_error, "typed": ""}
    shown = code_error if waiting and waiting["code"] and code_error else None
    return render(
        request,
        "account/verification_sent.html",
        {
            "waiting": waiting,
            "code_error": shown["error"] if shown else None,
            # The wrong code stays in the box, to be put right rather than typed again
            "code_typed": shown["typed"] if shown else "",
            "sign_in_url": verification.sign_in_url(request),
            "held_back_sentence": get_adapter(request).held_back_sentence(),
        },
    )


@never_cache
def verification_status(request):
    """For the waiting page's script (argonauth.js): has the address been confirmed
    somewhere else? This browser's own sign-up only; one small read (M-06)."""
    return JsonResponse({"state": verification.poll(request)})


@require_POST
def verification_send_again(request):
    if verification.verified_elsewhere(request):
        return verification.carry_on(request)
    result = verification.send_again(request)
    if result and result[1] == "sent":
        # One notice, in the site's words, whatever the address (allauth's own is not shown:
        # accounts/adapter.py, add_message). What else happened, the page says.
        messages.info(request, _("Verification email sent again to %(email)s.") % {"email": result[0]})
    return redirect("account_email_verification_sent")


@require_POST
def verification_code(request):
    """The code box on the waiting page (accounts/verification.py)."""
    if verification.verified_elsewhere(request):
        return verification.carry_on(request)
    response, error = verification.enter_code(request, request.POST.get("code", ""))
    if response is not None:
        return response
    if error:
        request.session[CODE_ERROR] = {"error": error, "typed": request.POST.get("code", "")[:12]}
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


PROOF_ERROR = "argonauth_confirm_proof_error"


@method_decorator(sensitive_post_parameters("password"), name="dispatch")
class ConfirmEmail(allauth_account.ConfirmEmailView):
    """allauth's page for a verification link, with these differences.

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
    sign in with its provider first, and comes back here (views._back_to_own_link).
    The emailed code, typed in the registering browser, needs none of this
    (accounts/verification.py).

    The page leads with the easy way out (back to the browser that registered, and the
    code there), because the other browser is usually a phone's mail app (Q-07). The right
    password confirms AND signs in, through allauth's ordinary sign-in so that two-factor
    still asks; a password just proved is not asked for again. The app's sign-in request
    cannot be carried here: it belongs to the browser that began it (its state and PKCE
    are the app's, in that browser), so this browser lands on the link's own page, which
    names the app and sends the person back to it. The registering browser moves on by
    itself (argonauth.js, verification.carry_on).

    A link opened again later says what became of it: confirmed, replaced by a newer
    sign-up (Q-08), run out, or not a link at all."""

    @staticmethod
    def match_link(url):
        """The key, if `url` is a confirmation link of this site (a path); else None."""
        from urllib.parse import urlsplit

        from django.urls import Resolver404, resolve

        parts = urlsplit(url or "")
        if parts.scheme or parts.netloc:
            return None
        try:
            found = resolve(parts.path)
        except Resolver404:
            return None
        return found.kwargs.get("key") if found.url_name == "account_confirm_email" else None

    def get(self, *args, **kwargs):
        self.pressed = False
        return super().get(*args, **kwargs)

    def post(self, *args, **kwargs):
        from allauth.account.internal.stagekit import unstash_login

        self.pressed = True
        here = self.request.get_full_path()
        try:
            confirmation = self.get_object()
        except Http404:
            return redirect(here)  # the page says what became of the link
        if not confirmation.email_address.can_set_verified():
            return redirect(here)
        if self._belongs_here(confirmation):
            login = unstash_login(self.request, peek=True)
            if login is not None and self.match_link(login.redirect_url):
                # The sign-in began from this link (with a provider, say) and ends on its
                # page, which says the address is confirmed: not twice (adapter.add_message)
                self.request.argonauth_link_page_says_it = True
            return super().post(*args, **kwargs)
        owner = confirmation.email_address.user
        error = self._prove(owner)
        if error and password_wait.refused(self.request):
            # Not checked at all (a wait was running): the page at once, with the password
            # still in its box and the button counting down, as at sign-in (U4-04, M4-02)
            form = ConnectPasswordForm(self.request.POST)
            form.full_clean()
            form.add_error("password", error)
            password_wait.keep_typed(self.request, form)
            self._proof_form, self._wait = form, password_wait.for_button(self.request)
            self.object = confirmation
            return self.render_to_response(self.get_context_data())
        if error:
            # Shown beside the box by the page this redirects to: Back and reload then
            # never offer to send the form again (U3-09). A wait it started is shown there too.
            self.request.session[PROOF_ERROR] = {
                "key": self.kwargs["key"], "error": error, "wait": password_wait.to_keep(self.request),
            }
            return redirect(here)
        return self._confirm_and_sign_in(confirmation, owner)

    def _confirm_and_sign_in(self, confirmation, owner):
        request = self.request
        if request.user.is_authenticated:
            self.logout()  # signed in as someone else: the page said this would happen
        app = verification.read_link_app(request.GET.get("app"), confirmation.email_address.pk)
        if app:
            request.argonauth_link_page_says_it = True
        # allauth's own confirming (which would also resume a sign-in of this account that
        # this browser had begun: then that is where it goes)
        address, response = email_verification.verify_email_and_resume(request, confirmation)
        if not address:
            return redirect(request.get_full_path())
        if response is not None:
            return response
        # With an app: the link's own page, which now names the app. Otherwise the account's home.
        onward = request.get_full_path() if app else settings.LOGIN_REDIRECT_URL
        login = Login(user=owner, redirect_url=onward, email=address.email)
        return login_flow.perform_password_login(request, {"username": owner.get_username()}, login)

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
            return password_wait.wrong(self.request, _("That isn't the password for this account."))
        return None

    def logout_other_user(self, confirmation):
        if self.pressed:
            super().logout_other_user(confirmation)

    def _dead_link(self):
        """What became of a link that confirms nothing now."""
        from django.core import signing

        from allauth.account import app_settings

        from . import emails

        try:
            pk = signing.loads(self.kwargs["key"], salt=app_settings.SALT, max_age=verification._link_lifetime())
        except signing.SignatureExpired:
            pk = signing.loads(self.kwargs["key"], salt=app_settings.SALT)
        except signing.BadSignature:
            return {"dead": "broken"}
        address = EmailAddress.objects.filter(pk=pk).select_related("user").first() if isinstance(pk, int) else None
        if address is None:
            return {"dead": "replaced" if isinstance(pk, int) and emails.was_replaced(pk) else "broken"}
        if not address.verified:
            can_sign_in = EmailAddress.objects.filter(user=address.user, verified=True).exists()
            return {"dead": "expired_added" if can_sign_in else "expired"}
        user = self.request.user
        return {
            "dead": "confirmed",
            "confirmed_email": address.email,
            "confirmed_account": address.user.get_username(),
            "signed_in_as_owner": user.is_authenticated and user.pk == address.user_id,
            "link_app": verification.read_link_app(self.request.GET.get("app"), address.pk),
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        request = self.request
        if not self.object:
            context.update(self._dead_link())
            context["register_url"] = reverse("account_signup")
            return context
        user = request.user
        address = self.object.email_address
        # The form posts to the link as it was opened: its ?app= is what names the app on the
        # page after (W-22, U4-02, M4-01). A wrong password's redirect keeps it as well.
        context["form_action"] = request.get_full_path()
        if user.is_authenticated and user.pk != address.user_id:
            context["signed_in_as_another"] = user.username
        context["link_app"] = verification.read_link_app(request.GET.get("app"), address.pk)
        if not self._belongs_here(self.object):
            owner = address.user
            context["proof"] = "password" if owner.has_usable_password() else "sign_in"
            form = getattr(self, "_proof_form", None) or ConnectPasswordForm()
            context["password_wait"] = getattr(self, "_wait", None)
            stored = request.session.pop(PROOF_ERROR, None) if request.method == "GET" else None
            if stored and stored.get("key") == self.kwargs["key"]:
                # The refusal from the POST before, as the box's own error, so that it is
                # beside the box and the box gets the cursor (argonauth.js; U3-09, M3-09)
                from django.forms.utils import ErrorDict

                form._errors = ErrorDict({"password": form.error_class([stored["error"]])})
                context["password_wait"] = password_wait.from_kept(stored.get("wait"))
            context["proof_form"] = form
            context["owner_username"] = owner.get_username()
            here = request.get_full_path()
            context["link_path"] = here
            # Signing in first works only for an account that can sign in: one with a
            # confirmed address. A new account cannot until this one is (M3-01), nor can its
            # password be reset (M4-03). The page words it as an address added (U4-14).
            context["adding"] = EmailAddress.objects.filter(user=owner, verified=True).exists()
            if context["adding"]:
                context["sign_in_url"] = f"{reverse('account_login')}?{urlencode({'next': here})}"
            else:
                context["register_url"] = reverse("account_signup")
            context["providers"] = sorted(
                {account.get_provider().name: account.provider for account in SocialAccount.objects.filter(user=owner)}.items()
            )
        return context


# --- Recognised browsers on the Sessions page (Ketura's Decision 13) ----------------------------

from allauth.usersessions.views import ListUserSessionsView  # noqa: E402

from . import recognised  # noqa: E402


class Sessions(ListUserSessionsView):
    """allauth's Sessions page, with the account's recognised browsers listed beneath its
    sessions (accounts/recognised.py), each with Forget, and Forget All."""

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "recognised": recognised.of_account(self.request, self.request.user)}


@require_POST
@login_required
def forget_recognised(request):
    """Forget one of the account's recognised browsers (`browser`, its id), or all of them
    (`browser=all`). Only being signed in is asked for: it only takes something away. Only
    the account's own are ever found; another account's id forgets nothing."""
    chosen = request.POST.get("browser", "")
    response = redirect("usersessions_list")
    if chosen == "all":
        recognised.forget_chosen(request, response, request.user)
        messages.success(request, _("No browser is recognised for your account now."))
    elif re.fullmatch(r"[0-9]{1,18}", chosen) and recognised.forget_chosen(request, response, request.user, int(chosen)):
        messages.success(request, _("That browser is no longer recognised."))
    return response


@require_POST
def forget_this_browser(request):
    """For someone who has just signed out: forget the token in this browser's own cookie,
    and nothing else. No sign-in needed; nothing but the cookie decides which."""
    response = redirect("account_login")
    recognised.forget_this_browser(request, response)
    messages.success(request, _("This browser is no longer recognised."))
    return response
