from django.conf import settings


def argonauth(request):
    return {
        "honeypot_field_name": getattr(settings, "ACCOUNT_SIGNUP_FORM_HONEYPOT_FIELD", None),
        "site_url": settings.SITE_URL,
        "app_links": settings.APP_LINKS,
        "devlang": settings.DEVLANG,
    }
