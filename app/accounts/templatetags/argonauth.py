import re

from django import template
from django.conf import settings
from django.utils.html import format_html
from django.utils.translation import gettext as _

from accounts import languages

register = template.Library()


@register.simple_tag
def dev_banner():
    """The bright strip across the top of every page of a dev machine's copy of the site
    (settings.DEV_BANNER), and nothing at all anywhere else. It brings its own stylesheet,
    because it shows on the site's pages, in the admin and on the bare error page, which
    share none (and the site's Content-Security-Policy allows no inline style). In English
    only, and marked as not for translating: nobody but the people building the site ever
    sees it."""
    if not settings.DEV_BANNER:
        return ""
    return format_html(
        '<link rel="stylesheet" href="{}dev-banner.css">'
        '<div class="dev-banner" role="note" translate="no"><strong>Dev Login Only</strong>. '
        "This is not for production use.</div>",
        settings.STATIC_URL,
    )


@register.simple_tag(takes_context=True)
def language_picker(context):
    """What the header's language picker shows: the languages this person may choose, and
    the two letters of the one the page is in."""
    code = context.get("LANGUAGE_CODE") or settings.LANGUAGE_CODE
    return {"languages": languages.offered(context.get("user")), "current": code, "short": languages.short(code)}


@register.filter
def without_placeholder(field):
    """allauth repeats each label as placeholder text. Every field here has a
    visible label, so the placeholder is noise (and vanishes as you type)."""
    attrs = field.field.widget.attrs
    attrs.pop("placeholder", None)
    if field.name in PLAIN_TYPING:
        # A phone must not capitalise or "correct" a username: iOS turned frodo into
        # Frodo, and the capital was then the username for good
        attrs.update({"autocapitalize": "none", "autocorrect": "off", "spellcheck": "false"})
    if field.name == "login":
        attrs["autocomplete"] = "username"  # allauth says "email"; a username goes here as often
    if field.name == "code" and any(cls.__module__.startswith("allauth.mfa") for cls in type(field.form).__mro__):
        # Authenticator codes and recovery codes are all digits: the phone's number pad
        attrs.update({"inputmode": "numeric", "autocomplete": "one-time-code"})
    return field


PLAIN_TYPING = ("username", "login", "requested", "email")


@register.simple_tag(takes_context=True)
def code_button_wait(context):
    """Seconds the button that submits an emailed code must still wait (accounts/codes.py).
    Used as data-countdown on that button; nothing is rendered for 0."""
    from accounts import codes

    request = context.get("request")
    return codes.button_wait(request) if request is not None and hasattr(request, "session") else 0


@register.filter
def verification_wait(email):
    """Seconds until another verification email may be sent to this address (0: now).
    For data-countdown on a "send it again" button: pressed sooner, nothing would be
    sent and, on the Email Addresses page, nothing said."""
    from accounts import verification

    return verification.seconds_before_another(email)


@register.filter
def browser(user_agent):
    """A User-Agent header as "Firefox on Windows" (accounts/useragent.py)."""
    from accounts.useragent import describe

    return describe(user_agent)


@register.simple_tag
def emailed_code_minutes():
    """How many minutes an emailed "Confirm It's You" code works for (allauth's
    ACCOUNT_LOGIN_BY_CODE_TIMEOUT), so that the page and the email say the same (U2-05)."""
    from allauth.account import app_settings

    return max(1, app_settings.LOGIN_BY_CODE_TIMEOUT // 60)


@register.filter
def connected_logins(user):
    """The names of an account's connected logins, as one phrase ("Discord or Google"),
    for a notice to an account that signs in with them rather than with a password."""
    from django.utils.text import get_text_list

    names = []
    for account in user.socialaccount_set.all():
        try:
            name = account.get_provider().name
        except Exception:  # noqa: BLE001 - a provider since removed from the settings
            name = account.provider
        if name not in names:
            names.append(name)
    return get_text_list(names, _("or"))


@register.simple_tag
def client_ip(request):
    """The address a request came from, as the security notices give it (allauth's
    adapter, which knows about the proxy in front of the site)."""
    from allauth.account.adapter import get_adapter

    try:
        return get_adapter(request).get_client_ip(request)
    except Exception:  # noqa: BLE001 - no address to give: the line says so rather than failing the email
        return "?"


@register.simple_tag(takes_context=True)
def recognised_after_sign_out(context):
    """True once, on the page that follows signing out here, if this browser is still
    recognised for an account (accounts/recognised.py): that page says so, with a button to
    forget it (Ketura's Decision 13)."""
    from accounts import recognised
    from accounts.adapter import AccountAdapter

    request = context.get("request")
    session = getattr(request, "session", None)
    if session is None or not session.pop(AccountAdapter.SIGNED_OUT_RECOGNISED, False):
        return False
    if not [key for key in session.keys() if key != "_session_expiry"]:
        # The mark was all it held: no session is left behind after sign-out, as the Privacy
        # page says (fifth pass N5-L7-02). The cookie goes with it.
        session.flush()
    return not request.user.is_authenticated and recognised.this_browser(request) is not None


# Pages whose address carries something that is not to be written into the page or sent
# back to it: an app's sign-out (the person's ID token), a provider's return (its one-use
# code and state), and the secret links. The language picker returns to such a page by its
# path alone, without the query; going back to one with the query would also repeat it.
_QUERY_KEPT_OUT = re.compile(r"(?i)^/(identity/o/logout|accounts/[\w-]+/login/callback/|accounts/(password/reset/key|confirm-email)/.)")


@register.simple_tag(takes_context=True)
def return_here(context):
    """Where the language picker sends the browser back to: this page, query and all, except
    on the pages above."""
    request = context.get("request")
    if request is None:
        return "/"
    if _QUERY_KEPT_OUT.match(request.path):
        return request.path
    return request.get_full_path()
