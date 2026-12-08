"""The sentences of allauth's and Django's that this site shows in words of its own.

`locale/en` gives each of them the site's English (the pairs are in
locale/en/LC_MESSAGES/django.po). Left at that, every other language would show
allauth's or Django's own translation of the original, in their voice and not the
site's. So each is named here, where `makemessages` finds it: it then has a place in
every language's catalog, with a note to the translator giving the English the site
really shows. Nothing in the app calls this module.

When a pair is added to locale/en, add its line here too (tests/test_translations.py
says so if one is forgotten), then `python update_translations.py`.
"""
from django.utils.translation import gettext_noop

REWORDED = (
    # Translators: the site's English for this is: Password (Again)
    gettext_noop("Password (again)"),
    # Translators: the site's English for this is: New Password (Again)
    gettext_noop("New Password (again)"),
    # Translators: the site's English for this is: That username or password is not correct.
    gettext_noop("The username and/or password you specified are not correct."),
    # Translators: the site's English for this is: That email address or password is not correct.
    gettext_noop("The email address and/or password you specified are not correct."),
    # Translators: the site's English for this is: That isn't your password.
    gettext_noop("Incorrect password."),
    # Translators: the site's English for this is: That code isn't right. Check it and try again.
    gettext_noop("Incorrect code."),
    # Translators: the site's English for this is: That address is now your primary address.
    gettext_noop("Primary email address set."),
    # Translators: the site's English for this is: We've sent an email to %(email)s. Follow the link in it to confirm the address.
    gettext_noop("Confirmation email sent to %(email)s."),
    # Translators: the site's English for this is: %(email)s has been removed from your account.
    gettext_noop("Removed email address %(email)s."),
    # Translators: the site's English for this is: %(email)s is your primary address, so it can't be removed. Make another address primary first.
    gettext_noop("You cannot remove your primary email address (%(email)s)."),
    # Translators: the site's English for this is: Only a verified address can be your primary address.
    gettext_noop("Your primary email address must be verified."),
    # Translators: the site's English for this is: That address is already on your account.
    gettext_noop("This email address is already associated with this account."),
    # Translators: the site's English for this is: You can't add more than %d email addresses.
    gettext_noop("You cannot add more than %d email addresses."),
    # Translators: the site's English for this is: Two-factor authentication is on.
    gettext_noop("Authenticator app activated."),
    # Translators: the site's English for this is: Two-factor authentication is off.
    gettext_noop("Authenticator app deactivated."),
    # Translators: the site's English for this is: You have a new set of recovery codes.
    gettext_noop("A new set of recovery codes has been generated."),
    # Translators: the site's English for this is: last sign-in
    gettext_noop("last login"),
    # Translators: the site's English for this is: Untick to switch the account off: they can no longer sign in. Do this rather than deleting the account.
    gettext_noop("Designates whether this user should be treated as active. Unselect this instead of deleting accounts."),
    # Translators: the site's English for this is: Can do everything in the admin, without being given each permission.
    gettext_noop("Designates that this user has all permissions without explicitly assigning them."),
)
