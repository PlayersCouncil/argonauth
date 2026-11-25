"""The error pages, made safe to draw whatever the request body holds.

Django's own error views check the CSRF token (so that the pages can carry one), and on a
POST that check reads the form. A body that cannot be read (a malformed multipart body,
too many fields) then raised a second time inside the 404 handler, which turned a plain
"no such page" into a server error and an admin mail, for anyone who sent one (audit G-09,
S-07). Here the body is read once first, its failure noted the way Django itself notes it
(the form is then empty), and the ordinary page is drawn.
"""
from django.core.exceptions import SuspiciousOperation
from django.http.multipartparser import MultiPartParserError
from django.views import defaults


def _with_unreadable_body_set_aside(view):
    def handler(request, *args, **kwargs):
        if request.method == "POST":
            try:
                request.POST  # noqa: B018  (reading it is the point)
            except (MultiPartParserError, SuspiciousOperation, OSError):
                request._mark_post_parse_error()
        return view(request, *args, **kwargs)

    return handler


bad_request = _with_unreadable_body_set_aside(defaults.bad_request)
permission_denied = _with_unreadable_body_set_aside(defaults.permission_denied)
page_not_found = _with_unreadable_body_set_aside(defaults.page_not_found)
server_error = _with_unreadable_body_set_aside(defaults.server_error)
