"""The error pages, made safe to draw whatever the request body holds; and a body declared
in a character set nobody can read, refused as a bad request.

Django's own error views check the CSRF token (so that the pages can carry one), and on a
POST that check reads the form. A body that cannot be read (a malformed multipart body,
too many fields, a form in a character set other than UTF-8) then raised a second time
inside the error view, which turned a plain "bad request" or "no such page" into a server
error, an admin mail, or an exception that left Django altogether (an empty 500 and a
traceback in the log), for anyone who sent one (audit G-09, S-07, Q-20). Here the body is
read once first, its failure noted the way Django itself notes it (the form is then
empty), and the ordinary page is drawn.
"""
import codecs

from django.core.exceptions import BadRequest
from django.views import defaults


def _with_unreadable_body_set_aside(view):
    def handler(request, *args, **kwargs):
        if request.method == "POST":
            try:
                request.POST  # noqa: B018  (reading it is the point)
            except Exception:  # noqa: BLE001  (whatever the body did, the error page is still drawn)
                request._mark_post_parse_error()
        return view(request, *args, **kwargs)

    return handler


bad_request = _with_unreadable_body_set_aside(defaults.bad_request)
permission_denied = _with_unreadable_body_set_aside(defaults.permission_denied)
page_not_found = _with_unreadable_body_set_aside(defaults.page_not_found)
server_error = _with_unreadable_body_set_aside(defaults.server_error)


def _is_readable_text_encoding(name):
    try:
        info = codecs.lookup(name)
        b"a".decode(info.name)
    except (LookupError, ValueError, TypeError):
        return False
    return getattr(info, "_is_text_encoding", True)


class UnreadableCharsetMiddleware:
    """A form declared in a character set that is not a text encoding at all (charset=rot13,
    charset=hex: Python knows the name, but it decodes bytes to bytes) makes Django's form
    parser raise a LookupError wherever the form is first read, which is the CSRF check: a
    server error and an admin mail for anyone who sends one (audit Q-20). Refused here as a
    400 before anything reads the form. The body itself is not read here. (Any other
    character set Django turns into a 400 itself, or reads with replacement characters.)"""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.encoding and not _is_readable_text_encoding(request.encoding):
            request._mark_post_parse_error()
            raise BadRequest("The form's declared character set is not one a form can be written in")
        return self.get_response(request)
