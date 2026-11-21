from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.utils.translation import gettext as _

from .models import Link
from .systems import ADMIN, CREATED, EMAIL, PASSWORD, SESSION, SYSTEMS

# Rows of the Linked Accounts screen, in order (mellon-plan 02). Red Book has
# no row: after cutover a Red Book account simply is the Argonauth account.
ROW_ORDER = ["gemp", "wiki", "forum", "tlhh", "cc"]


def _proof_descriptions():
    return {
        PASSWORD: _("shown by its password"),
        SESSION: _("connected while signed in there"),
        EMAIL: _("shown by a code sent to its email address"),
        CREATED: _("created with this account"),
        ADMIN: _("linked by an admin"),
    }


@login_required
def linked_accounts(request):
    proofs = _proof_descriptions()
    by_system = {}
    for link in Link.objects.filter(user=request.user):
        link.proof_description = proofs[link.proof]
        by_system.setdefault(link.system, []).append(link)

    rows = []
    for key in ROW_ORDER:
        system = SYSTEMS[key]
        links = by_system.get(key, [])
        connect_url = settings.LINK_CONNECT_URLS.get(key, "")
        # A system nobody can connect yet, and that this person has nothing in, is not shown
        if not links and not connect_url and key not in settings.LINK_ROWS_ALWAYS_SHOWN:
            continue
        many = system.max_per_account is None
        rows.append(
            {
                "system": system,
                "links": links,
                "many": many,
                "can_add": many or len(links) < system.max_per_account,
                "connect_url": connect_url,
                "empty_text": _("No %(system)s account linked.") % {"system": system.label},
                # Only for systems that will have a link page of their own
                "unavailable_text": (
                    _("To link one, sign in to %(system)s and choose “Connect Argonauth” there.")
                    % {"system": system.label}
                    if key in settings.LINK_CONNECT_URLS
                    else ""
                ),
            }
        )
    return render(request, "links/linked_accounts.html", {"rows": rows})
