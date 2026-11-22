"""The systems an old account can live in, and the rules for linking each.

The contract is mellon-plan/02-identity-and-linking.md. `max_per_account` and
`proofs` are settings, not schema: "forum: many" later is a change here.
"""
from dataclasses import dataclass

PASSWORD, SESSION, EMAIL, CREATED, ADMIN = "password", "session", "email", "created", "admin"
PROOFS = {
    PASSWORD: "Password checked by the system that owns the account",
    SESSION: "Already signed in to the old system when linking",
    EMAIL: "Code received at the old account's registered address",
    CREATED: "Account was created through Argonauth",
    ADMIN: "An admin vouched",
}


@dataclass(frozen=True)
class System:
    key: str
    label: str
    max_per_account: int | None  # None: no limit
    # Proofs an app may assert through the Link API. ADMIN is never among
    # them: an admin link is made by an admin, in Argonauth's own admin.
    proofs: frozenset


SYSTEMS = {
    s.key: s
    for s in [
        # A live account with a collection and trophies; Gemp has no emails, so never EMAIL
        System("gemp", "GEMP", None, frozenset({PASSWORD, SESSION, CREATED})),
        # After cutover a Red Book account is the Argonauth account
        System("redbook", "Red Book", 1, frozenset({CREATED})),
        System("wiki", "LOTR-TCG Wiki", 1, frozenset({SESSION, PASSWORD, EMAIL})),
        System("forum", "PC Forum", 1, frozenset({SESSION, PASSWORD, EMAIL})),
        # Attribution of old posts; nobody logs in to these
        System("tlhh", "The Last Homely House", None, frozenset({PASSWORD, EMAIL})),
        System("cc", "CobraCards", None, frozenset({PASSWORD, EMAIL})),
    ]
}

SYSTEM_CHOICES = [(s.key, s.label) for s in SYSTEMS.values()]
PROOF_CHOICES = list(PROOFS.items())

# How much of a system's links a client is shown
VISIBLE_ALL, VISIBLE_PRIMARY = "all", "primary"
