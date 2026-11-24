from django import template
from django.utils.translation import gettext as _

register = template.Library()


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
    if field.name == "code" and type(field.form).__module__.startswith("allauth.mfa"):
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
def browser_name(user_agent):
    """"Firefox on Windows" from what a browser calls itself, for the Sessions page. A
    best guess from the usual marks; anything unrecognised is shown as it came, shortened."""
    agent = user_agent or ""
    browsers = (("Edg", "Edge"), ("OPR", "Opera"), ("Firefox", "Firefox"), ("FxiOS", "Firefox"), ("CriOS", "Chrome"), ("Chrome", "Chrome"), ("Safari", "Safari"))
    systems = (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"), ("Mac OS X", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux"))
    browser = next((name for mark, name in browsers if mark in agent), "")
    system = next((name for mark, name in systems if mark in agent), "")
    if browser and system:
        return _("%(browser)s on %(system)s") % {"browser": browser, "system": system}
    return browser or system or agent[:60]
