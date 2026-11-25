"""gunicorn's access log (docker logs <instance>).

Two things differ from gunicorn's default. The address logged is the visitor's, as host
nginx reports it, where the default logs the Docker gateway on every line. And the links
that are themselves secrets (a password-reset link, an email-verification link) are
logged without the secret part: anyone who could read the log could otherwise use one
that had not been used yet (audit R-21). The same for the ID token in an app's sign-out
address.
"""
import posixpath
import re
from urllib.parse import quote, unquote, unquote_plus

from gunicorn.glogging import Logger

# Matched against the path as Django would read it (_plain): percent-decoded, so that
# /accounts/%63onfirm-email/<key>/ or /identity/o/%6cogout?... is blanked too, and with runs
# of slashes and dot segments taken out, which nginx would have taken out before matching
# its own locations.
SECRET_LINKS = re.compile(r"(/accounts/(?:password/reset/key|confirm-email)/)[^/]+")
# An app's sign-out address carries the person's whole ID token (email address, username)
# in its query string: logged without it
SIGN_OUT = re.compile(r"/identity/o/logout/?$")
# A path (and its query string, if any) in a request line, a path atom or a referer
_TARGET = re.compile(r"(?P<path>/[^\s?#\"]*)(?P<query>\?[^\s#\"]*)?")


def _plain(path):
    plain = re.sub(r"/+", "/", unquote(path, errors="replace"))
    normal = posixpath.normpath(plain)
    return normal + "/" if plain.endswith("/") and normal != "/" else normal


def _blank(match):
    path, query = match["path"], match["query"] or ""
    if query and SECRET_LINKS.search(_plain(unquote_plus(query, errors="replace"))):
        query = "?-"  # a secret link carried along, as `next` for instance
    plain = _plain(path)
    secret = SECRET_LINKS.search(plain)
    if secret:
        # Written out from the decoded path, so it is quoted again: what was typed is not
        # copied into the log raw
        before, after = plain[: secret.end(1)], plain[secret.end():]
        return quote(before, safe="/:") + "-" + quote(after, safe="/") + query
    if query and SIGN_OUT.search(plain):
        return path + "?-"
    return path + query


def without_secrets(text):
    return _TARGET.sub(_blank, text)


class AccessLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for name in ("r", "U", "f"):  # request line, path, referer
            if isinstance(atoms.get(name), str):
                atoms[name] = without_secrets(atoms[name])
        query = atoms.get("q")
        if query and (
            SIGN_OUT.search(_plain(environ.get("PATH_INFO", "")))
            or SECRET_LINKS.search(_plain(unquote_plus(query, errors="replace")))
        ):
            atoms["q"] = "-"  # the query string on its own
        return atoms


logger_class = AccessLogger
access_log_format = '%({x-real-ip}i)s %(t)s "%(r)s" %(s)s %(b)s %(M)sms "%(a)s"'
