from django.conf import settings
from django.utils.functional import SimpleLazyObject

from oidc.views import asking_app


def argonauth(request):
    return {
        "honeypot_field_name": getattr(settings, "ACCOUNT_SIGNUP_FORM_HONEYPOT_FIELD", None),
        "site_url": settings.SITE_URL,
        "contact_email": settings.CONTACT_EMAIL,
        "app_links": settings.APP_LINKS,
        "devlang": settings.DEVLANG,
        # Lazily: most pages never ask
        "asking_app": SimpleLazyObject(lambda: asking_app(request)),
    }
