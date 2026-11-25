"""The admin's headings in Title Case, as every heading on the site is (audit U2-21).
Django's own are in sentence case ("Select user to change", "Change password: frodo")."""
from django import template

register = template.Library()


@register.filter
def heading(text):
    """Every word of `text` capitalised, up to the first ": ". What follows that is a
    name (a username, an address) and is left exactly as it is."""
    text = str(text)
    head, sep, rest = text.partition(": ")
    head = " ".join(word[:1].upper() + word[1:] for word in head.split(" "))
    return head + sep + rest
