"""The apps docker/.env declares (settings.DECLARED_CLIENTS), registered at start.

An installation's apps are written down in one place, its docker/.env: for each, the
address it returns people to and the secret it shares with this site. `manage.py prepare`
calls `sync` at every start, which registers each declared app or brings it up to date,
secret included: changing a secret is changing it in docker/.env (and in the app's own
settings) and restarting. Apps that are not declared are left exactly as they are.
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
        save_client(
            client_id=declared["client_id"], name=declared["name"],
            redirect_uris=declared["redirect_uris"], post_logout_uris=declared["post_logout_uris"],
            system=declared["system"], visible=declared["visible"], site=declared["site"],
            secret=declared["secret"] if secret_changes else None,
        )
        what = "registered" if client is None else ("updated, with a new secret" if secret_changes else "up to date")
        lines.append(f"app '{declared['client_id']}' ({declared['name']}): {what}")
    return lines
