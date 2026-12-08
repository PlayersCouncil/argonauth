"""The languages a person can choose from, for the two places one is chosen: the picker in
the header of every page (templates/_topbar.html, views.choose_language) and the profile form."""
from django.conf import settings


def offered(user=None):
    """(code, the language's name in itself) for each language `user` may choose. DevLang,
    which only a dev machine has (settings.DEVLANG), is for admins."""
    staff = user is not None and user.is_authenticated and user.is_staff
    return [(code, name) for code, name in settings.LANGUAGES if staff or code != settings.DEVLANG]


def short(code):
    """What the closed picker shows: "EN", and "PT" for pt-br."""
    return code[:2].upper()
