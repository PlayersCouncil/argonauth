"""A browser's User-Agent header in words a person recognises: "Firefox on Windows".

Security emails used to print the raw header (audit U-41). This is a rough reading, good
for "was that me?", not a fingerprint: browsers can claim to be anything.
"""
from django.utils.translation import gettext as _

# First match wins: order matters (Edge and Opera also say Chrome; Chrome also says Safari)
BROWSERS = (
    ("Edg/", "Edge"), ("EdgA/", "Edge"), ("EdgiOS/", "Edge"),
    ("OPR/", "Opera"), ("SamsungBrowser/", "Samsung Internet"),
    ("Firefox/", "Firefox"), ("FxiOS/", "Firefox"),
    ("CriOS/", "Chrome"), ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)
SYSTEMS = (
    ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("CrOS", "ChromeOS"),
    ("Windows", "Windows"), ("Macintosh", "Mac"), ("Mac OS X", "Mac"), ("Linux", "Linux"),
)


def _first(table, text):
    return next((name for marker, name in table if marker in text), None)


def describe(user_agent):
    """'Firefox on Windows', 'Firefox', 'a browser on Android', or 'an unknown browser'.
    Browser and system names are names: not translated."""
    text = user_agent or ""
    browser, system = _first(BROWSERS, text), _first(SYSTEMS, text)
    if browser and system:
        return _("%(browser)s on %(system)s") % {"browser": browser, "system": system}
    if browser:
        return browser
    if system:
        return _("a browser on %(system)s") % {"system": system}
    return _("an unknown browser")
