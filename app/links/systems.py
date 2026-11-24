"""The systems an old account can live in, and the rules for linking each.

The contract is mellon-plan/02-identity-and-linking.md. `max_per_account` and
`proofs` are settings, not schema: "forum: many" later is a change here.
"""
import re
from dataclasses import dataclass

PASSWORD, SESSION, EMAIL, CREATED, ADMIN = "password", "session", "email", "created", "admin"
PROOFS = {
    PASSWORD: "Password checked by the system that owns the account",
    SESSION: "Already signed in to the old system when linking",
    EMAIL: "Code received at the old account's registered address",
    CREATED: "Account was created through Argonauth",
    ADMIN: "An admin vouched",
}


# What an old account's ID may look like. One account must have one spelling: Gemp reads
# "012345", " 12345" and "12345" as the same player, and Argonauth would have kept them as
# three links for three different people (audit R-20). So an ID is refused unless it is
# already in its one plain form. Nothing is tidied up on the way in: an app sending
# anything else has a fault worth hearing about.
NUMBER = re.compile(r"[1-9][0-9]{0,18}")           # a database row number, as text
PLAIN = re.compile(r"[a-z0-9][a-z0-9._:-]{0,63}")  # lower case, no spaces: the database ignores case


@dataclass(frozen=True)
class System:
    key: str
    label: str
    max_per_account: int | None  # None: no limit
    # Proofs an app may assert through the Link API. ADMIN is never among
    # them: an admin link is made by an admin, in Argonauth's own admin.
    proofs: frozenset
    id_form: re.Pattern = PLAIN

    def is_an_id(self, external_id):
        return isinstance(external_id, str) and self.id_form.fullmatch(external_id) is not None


SYSTEMS = {
    s.key: s
    for s in [
        # A live account with a collection and trophies; Gemp has no emails, so never EMAIL
        System("gemp", "GEMP", None, frozenset({PASSWORD, SESSION, CREATED}), NUMBER),  # player.id
        # After cutover a Red Book account is the Argonauth account
        System("redbook", "Red Book", 1, frozenset({CREATED})),
        System("wiki", "LOTR-TCG Wiki", 1, frozenset({SESSION, PASSWORD, EMAIL}), NUMBER),  # MediaWiki user_id
        System("forum", "PC Forum", 1, frozenset({SESSION, PASSWORD, EMAIL}), NUMBER),  # phpBB user_id
        # Attribution of old posts; nobody logs in to these
        System("tlhh", "The Last Homely House", None, frozenset({PASSWORD, EMAIL})),
        System("cc", "CobraCards", None, frozenset({PASSWORD, EMAIL})),
    ]
}

SYSTEM_CHOICES = [(s.key, s.label) for s in SYSTEMS.values()]
PROOF_CHOICES = list(PROOFS.items())

# How much of a system's links a client is shown
VISIBLE_ALL, VISIBLE_PRIMARY = "all", "primary"
