from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext as _

from .models import Link
from .systems import ADMIN, CREATED, EMAIL, PASSWORD, SESSION, SYSTEMS

# The sections of the PC Accounts screen, in the order Ketura set (2026-11-22).
# The forum has no section; a forum link, if one exists, is still told to the forum.
SECTIONS = ["gemp", "wiki", "redbook", "tlhh", "cc"]


def _proof_descriptions():
    return {
        PASSWORD: _("Password"),
        SESSION: _("Signed In There"),
        EMAIL: _("Emailed Code"),
        CREATED: _("Created With This Account"),
        ADMIN: _("An Admin"),
    }


@login_required
def pc_accounts(request):
    proofs = _proof_descriptions()
    by_system = {}
    for link in Link.objects.filter(user=request.user):
        link.proof_description = proofs[link.proof]
        by_system.setdefault(link.system, []).append(link)

    sections = []
    for key in SECTIONS:
        system = SYSTEMS[key]
        links = by_system.get(key, [])
        sections.append(
            {
                "system": system,
                "links": links,
                "show_primary": len(links) > 1,
                # Red Book claims are made on Red Book itself: a pointer there, no button here
                "is_redbook": key == "redbook",
                "can_add": system.max_per_account is None or len(links) < system.max_per_account,
                # The app's own link page, since only the app can check its own passwords.
                # Blank until the app has one (and for TLHH and CobraCards, until the verifier exists).
                "link_url": settings.LINK_CONNECT_URLS.get(key, ""),
            }
        )
    return render(
        request,
        "links/pc_accounts.html",
        {"sections": sections, "has_links": bool(by_system), "redbook_url": settings.REDBOOK_URL},
    )
