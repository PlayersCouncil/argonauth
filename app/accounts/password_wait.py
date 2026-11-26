"""The wait on wrong passwords, as the pages that check a password themselves show it: "You
Already Have An Account" (views.connect_existing_view) and the confirmation link opened in
another browser (views.ConfirmEmail). Sign-in, "Confirm It's You" and Change Password show it
through allauth's forms (adapter.validation_error, allauth_forms.LoginForm); these two pages
are not allauth forms, and showed none of it (U4-04, M4-02).

The same three things as sign-in:
- the wrong password that starts a wait says so at once ("... Try again in 3 seconds.");
- the button waits, counting down, with that sentence (argonauth.js, button[data-countdown]);
- a password that was not checked at all (the wait was running) stays in its box.

What the wait is, and how it grows, is accounts/throttle.py's; adapter._say_wait notes it
on the request (`argonauth_password_wait`) as a password is checked.
"""
import math
import time

from django.utils.translation import gettext as _


def _noted(request):
    return getattr(request, "argonauth_password_wait", None)


def refused(request):
    """Was the password just sent not checked at all, because a wait was running?"""
    wait = _noted(request)
    return bool(wait and wait.get("refused"))


def wrong(request, sentence):
    """`sentence` for a wrong password, with the wait it has just started, if it started one."""
    from .adapter import _seconds

    wait = _noted(request)
    if wait and not wait.get("refused"):
        return _("%(wrong)s Try again in %(time)s.") % {"wrong": sentence, "time": _seconds(wait["seconds"])}
    return sentence


def keep_typed(request, form, field="password"):
    """On a refusal, the password is still in its box when the form comes back."""
    if refused(request):
        form.fields[field].widget.render_value = True


def for_button(request):
    """{"seconds", "words"} for the button's data-countdown and data-countdown-words, or None."""
    wait = _noted(request)
    return {"seconds": wait["seconds"], "words": wait["words"]} if wait else None


def to_keep(request):
    """The wait, to be shown on the page a redirect leads to (kept in the session with the error)."""
    wait = _noted(request)
    return {"until": time.time() + wait["seconds"], "words": wait["words"]} if wait else None


def from_kept(kept):
    """for_button's answer from to_keep's, with the seconds that are left; None once it is over."""
    if not kept:
        return None
    left = math.ceil(kept["until"] - time.time())
    return {"seconds": left, "words": kept["words"]} if left > 0 else None
