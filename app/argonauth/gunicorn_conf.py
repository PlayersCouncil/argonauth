"""gunicorn's access log (docker logs <instance>).

Two things differ from gunicorn's default. The address logged is the visitor's, as host
nginx reports it, where the default logs the Docker gateway on every line. And the links
that are themselves secrets (a password-reset link, an email-verification link) are
logged without the secret part: anyone who could read the log could otherwise use one
that had not been used yet (audit R-21).
"""
import re

from gunicorn.glogging import Logger

SECRET_LINKS = re.compile(r"(/accounts/(?:password/reset/key|confirm-email)/)[^/?\s]+")


def without_secrets(text):
    return SECRET_LINKS.sub(r"\1-", text)


class AccessLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for name in ("r", "U", "f"):  # request line, path, referer
            if isinstance(atoms.get(name), str):
                atoms[name] = without_secrets(atoms[name])
        return atoms


logger_class = AccessLogger
access_log_format = '%({x-real-ip}i)s %(t)s "%(r)s" %(s)s %(b)s %(M)sms "%(a)s"'
