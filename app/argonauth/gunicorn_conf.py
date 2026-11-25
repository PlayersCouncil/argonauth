"""gunicorn's access log (docker logs <instance>).

Two things differ from gunicorn's default. The address logged is the visitor's, as host
nginx reports it, where the default logs the Docker gateway on every line. And the links
that are themselves secrets (a password-reset link, an email-verification link) are
logged without the secret part: anyone who could read the log could otherwise use one
that had not been used yet (audit R-21). The same for the ID token in an app's sign-out
address.
"""
import re

from gunicorn.glogging import Logger

SECRET_LINKS = re.compile(r"(/accounts/(?:password/reset/key|confirm-email)/)[^/?\s]+", re.I)
# An app's sign-out address carries the person's whole ID token (email address, username)
# in its query string: logged without it
SIGN_OUT_QUERY = re.compile(r"(/identity/o/logout)\?[^\s\"]*", re.I)
SIGN_OUT_PATH = re.compile(r"/identity/o/logout/?$", re.I)


def without_secrets(text):
    return SIGN_OUT_QUERY.sub(r"\1?-", SECRET_LINKS.sub(r"\1-", text))


class AccessLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for name in ("r", "U", "f"):  # request line, path, referer
            if isinstance(atoms.get(name), str):
                atoms[name] = without_secrets(atoms[name])
        # The request line is logged as sent, so a link written with percent-encoding
        # (/identity/o/%6cogout?...) would pass the patterns above. The path as decoded
        # decides instead, and such a request is logged with that path, blanked.
        path = environ.get("PATH_INFO", "")
        blanked = without_secrets(path)
        if blanked != path or SIGN_OUT_PATH.search(path):
            query = "?-" if environ.get("QUERY_STRING") else ""
            atoms["r"] = f'{environ.get("REQUEST_METHOD", "-")} {blanked}{query} {environ.get("SERVER_PROTOCOL", "-")}'
            atoms["U"] = blanked
            atoms["q"] = "-"  # the query string on its own
        return atoms


logger_class = AccessLogger
access_log_format = '%({x-real-ip}i)s %(t)s "%(r)s" %(s)s %(b)s %(M)sms "%(a)s"'
