"""What each kind of account-log line means, in a plain sentence, for the admin's Account
Log page (audit U3-08). One mapping, in one place: a kind that is not here is shown as its
code. The codes stay visible beside the sentences, since the README and the Remove
Two-Factor page refer to them by name.

Sentences only, for admins reading about someone else's account: the line's detail (who,
why, from what to what) is shown beside it.
"""
from django.utils.translation import gettext_lazy as _

SENTENCES = {
    # Signing in
    "signed_up": _("Registered."),
    "password_accepted": _("Gave the right password (a sign-in, before any second step)."),
    "signed_in": _("Signed in."),
    "wrong_password": _("A wrong password was given for this account."),
    "recovery_code_used": _("Used a two-factor recovery code."),
    "recognised_browser_forgotten": _("Forgot a recognised browser."),
    "recognised_browsers_forgotten": _("Forgot every recognised browser."),
    # The person's own changes
    "password_changed": _("Changed their password."),
    "password_set": _("Set a password."),
    "password_reset": _("Reset their password from an emailed link."),
    "email_verified": _("Confirmed an email address."),
    "email_added": _("Added an email address."),
    "email_removed": _("Removed an email address."),
    "primary_email_changed": _("Changed their main email address."),
    "login_connected": _("Connected a login."),
    "login_removed": _("Removed a connected login."),
    "two_factor_added": _("Set up two-factor authentication."),
    "two_factor_removed": _("Removed two-factor authentication."),
    "username_changed": _("The username changed."),
    "display_name_changed": _("The display name changed."),
    "language_changed": _("The language changed."),
    "enabled": _("The account was switched on."),
    "disabled": _("The account was switched off."),
    # An admin's actions: the detail names the admin and the reason
    "created_by_admin": _("An admin made this account."),
    "changed_by_admin": _("An admin changed the account's page."),
    "password_set_by_admin": _("An admin set a new password."),
    "password_disabled_by_admin": _("An admin switched off password sign-in."),
    "email_replaced_by_admin": _("An admin replaced the email address."),
    "login_removed_by_admin": _("An admin removed a connected login."),
    "username_changed_by_admin": _("An admin changed the username."),
    "username_request_approved": _("An admin approved a username request."),
    "two_factor_removed_by_admin": _("An admin removed two-factor authentication."),
    "link_added_by_admin": _("An admin linked an old account."),
    "link_removed_by_admin": _("An admin unlinked an old account."),
    "held_name_released_by_admin": _("An admin released the hold on an old username."),
}


def sentence(kind):
    """The plain sentence for a kind of line, or the kind itself if it has none."""
    return SENTENCES.get(kind, kind)
