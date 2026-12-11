"""The apps docker/.env declares (settings.DECLARED_CLIENTS), registered at start.

An installation's apps are written down in one place, its docker/.env: for each, the
address it returns people to and the secret it shares with this site. `manage.py prepare`
calls `sync` at every start, which registers each declared app or brings it up to date,
secret included: changing a secret is changing it in docker/.env (and in the app's own
settings) and restarting. The address people are sent to after sign-out is kept as
registered when docker/.env leaves it out. Apps that are not declared are left exactly as they are.
"""
from django.conf import settings

from .clients import lookup, save_client


def sync():
    """Register or update every declared app. Returns one line about each."""
    lines = []
    for declared in settings.DECLARED_CLIENTS:
        client = lookup(declared["client_id"])
        # The stored secret is a hash: a declared secret that already matches it is left
        # alone, so that an unchanged secret is not hashed anew at every start
        secret_changes = client is None or not client.check_secret(declared["secret"])
        before = _as_registered(client)
        client, _ = save_client(
            client_id=declared["client_id"], name=declared["name"],
            redirect_uris=declared["redirect_uris"], post_logout_uris=declared["post_logout_uris"],
            system=declared["system"], visible=declared["visible"], site=declared["site"],
            secret=declared["secret"] if secret_changes else None,
        )
        if before is None:
            what = "registered"
        elif secret_changes:
            what = "updated, with a new secret"
        else:
            what = "updated" if _as_registered(client) != before else "up to date"
        lines.append(f"app '{declared['client_id']}' ({declared['name']}): {what}")
    return lines


def _as_registered(client):
    """Everything about a registration but its secret, to tell whether a start changed it."""
    if client is None:
        return None
    profile = getattr(client, "argonauth", None)
    return (
        client.name, client.get_redirect_uris(), client.get_post_logout_redirect_uris(), client.get_scopes(),
        profile and (profile.system, profile.visible_systems, profile.site),
    )
