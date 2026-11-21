from django.utils import translation


class AccountLanguageMiddleware:
    """A signed-in person sees the language saved on their account, whatever
    the browser asks for. Signed-out visitors get LocaleMiddleware's choice
    (the language picker's cookie, then the browser's preference)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            translation.activate(user.language)
            request.LANGUAGE_CODE = translation.get_language()
        response = self.get_response(request)
        if user is not None and user.is_authenticated:
            response.headers.setdefault("Content-Language", request.LANGUAGE_CODE)
        return response
