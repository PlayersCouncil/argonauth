"""Second factors (authenticator secrets, recovery-code seeds) are encrypted in the database.

allauth stores them as they are unless told otherwise, so one copy of the database (a
nightly dump, say) held a working second factor for every account (audit R-06).

The key is ARGONAUTH_MFA_KEY, a key of its own: it encrypts and nothing else, so it can be
changed, and an old one retired, without touching sessions or emailed links (audit S-06).
While it is being changed the old key goes in ARGONAUTH_MFA_KEY_OLD, and
`manage.py reencrypt_second_factors` rewrites every row under the new one; then the old
key can go (docs/OPERATIONS.md, "Changing The Secret Keys").

Three forms can be found in a row:

    enc2:<token>   under ARGONAUTH_MFA_KEY (or one in ARGONAUTH_MFA_KEY_OLD): the current form
    enc1:<token>   under a key derived from ARGONAUTH_SECRET_KEY, as written before the key of
                   its own existed (development databases)
    anything else  in the clear, as written before encryption existed (development databases).
                   Refused: anyone able to write one row of the database could otherwise plant
                   a second factor they know (audit, third pass). A dev machine with old rows
                   sets ARGONAUTH_MFA_ACCEPT_PLAINTEXT=1 and runs the command once.

Rows not in the current form under the current key are rewritten when they are next used
to sign in, and all at once by the command.

A row that no configured key reads (a dump restored from before a key change, a key
removed too soon) raises UnreadableSecondFactor. Signing in and "Confirm It's You" then
tell the person, and let nobody in (accounts/totp_forms.py); they never fail with a
server error.

The authenticator key shown while two-factor is being set up waits in the session (a row
of the database) until it is activated. It waits there sealed too: `seal_pending` and
`open_pending`.
"""
import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import transaction

from allauth.mfa.adapter import DefaultMFAAdapter

log = logging.getLogger(__name__)

PREFIX = "enc2:"
LEGACY_PREFIX = "enc1:"

REENCRYPTED, CURRENT = "re-encrypted", "already current"


def _derive(label, key):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"{label}\0{key}".encode()).digest()))


def _keys():
    return [settings.SECOND_FACTOR_KEY, *settings.SECOND_FACTOR_KEY_FALLBACKS]


def _fernet():
    """The current key first (it encrypts), then the old ones (they only read)."""
    return MultiFernet([_derive("argonauth.mfa.key", key) for key in _keys()])


def _current_fernet():
    return _derive("argonauth.mfa.key", settings.SECOND_FACTOR_KEY)


def _legacy_fernet():
    return MultiFernet([
        _derive("argonauth.mfa.secret", key) for key in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    ])


class UnreadableSecondFactor(ValueError):
    """A stored second factor that no configured key reads, or one stored in the clear."""


def read(stored):
    """(plain text, whether `stored` is already in the current form under the current key).
    UnreadableSecondFactor (a ValueError) if no configured key reads it, or if it is in the
    clear and that is not allowed here."""
    if stored.startswith(PREFIX):
        token = stored[len(PREFIX):].encode()
        try:
            plain = _fernet().decrypt(token).decode()
        except InvalidToken:
            raise UnreadableSecondFactor(
                "A two-factor secret cannot be read with ARGONAUTH_MFA_KEY or ARGONAUTH_MFA_KEY_OLD: "
                "has the key changed? See docs/OPERATIONS.md, \"Changing The Secret Keys\"."
            )
        try:
            _current_fernet().decrypt(token)
            return plain, True
        except InvalidToken:
            return plain, False
    if stored.startswith(LEGACY_PREFIX):
        try:
            return _legacy_fernet().decrypt(stored[len(LEGACY_PREFIX):].encode()).decode(), False
        except InvalidToken:
            raise UnreadableSecondFactor(
                "A two-factor secret from before ARGONAUTH_MFA_KEY existed cannot be read: it needs the "
                "ARGONAUTH_SECRET_KEY it was written under (in ARGONAUTH_SECRET_KEY or ARGONAUTH_SECRET_KEY_OLD)."
            )
    if settings.SECOND_FACTOR_PLAINTEXT_ACCEPTED:
        return stored, False  # in the clear, on a dev machine that allows it
    raise UnreadableSecondFactor(
        "A two-factor secret is stored in the clear, and is refused. On a dev machine, set "
        "ARGONAUTH_MFA_ACCEPT_PLAINTEXT=1 and run reencrypt_second_factors once."
    )


def seal(text):
    return PREFIX + _fernet().encrypt(text.encode()).decode()


# The authenticator key waiting in the session while set-up is under way (allauth keeps it
# under this name), and how long it may wait. Sealed under the second-factor key, with the
# time it was made inside the seal, so that a copy of the session table holds no usable key
# and an abandoned set-up stops holding one after PENDING_KEY_SECONDS (audit Q-13).
PENDING_KEY_SECONDS = 60 * 60


def seal_pending(secret):
    return PREFIX + _current_fernet().encrypt(secret.encode()).decode()


def open_pending(stored):
    """The waiting key, or None if there is none, it is too old, or it cannot be read."""
    if not isinstance(stored, str) or not stored.startswith(PREFIX):
        return None
    try:
        return _fernet().decrypt(stored[len(PREFIX):].encode(), ttl=PENDING_KEY_SECONDS).decode()
    except InvalidToken:
        return None


# The values in an authenticator's data that are secret (allauth's TOTP and recovery codes)
_SECRET_VALUES = ("secret", "seed")
_SECRET_LISTS = ("migrated_codes",)


def reencrypt(authenticator_id):
    """Rewrite one authenticator row so that every secret in it is in the current form under
    the current key. Returns REENCRYPTED or CURRENT; ValueError if a secret cannot be read
    (the row is then left as it was)."""
    from allauth.mfa.models import Authenticator

    with transaction.atomic():
        row = Authenticator.objects.select_for_update().get(pk=authenticator_id)
        data, changed = dict(row.data), False
        for name in _SECRET_VALUES:
            if isinstance(data.get(name), str):
                plain, current = read(data[name])
                if not current:
                    data[name], changed = seal(plain), True
        for name in _SECRET_LISTS:
            if isinstance(data.get(name), list):
                values = []
                for value in data[name]:
                    plain, current = read(value)
                    values.append(value if current else seal(plain))
                    changed = changed or not current
                data[name] = values
        if not changed:
            return CURRENT
        row.data = data
        row.save(update_fields=["data"])
        return REENCRYPTED


def bring_up_to_date(sender, user, **kwargs):
    """After a second factor is used: rewrite any of the account's rows still in an old
    form or under an old key, so that none is left in the clear or under a retiring key
    for longer than it takes its owner to sign in."""
    from allauth.mfa.models import Authenticator

    for pk in Authenticator.objects.filter(user=user).values_list("pk", flat=True):
        try:
            reencrypt(pk)
        except ValueError as error:
            log.warning("two-factor row %s of account %s not re-encrypted: %s", pk, user.pk, error)


def register():
    from allauth.mfa.signals import authenticator_used

    authenticator_used.connect(bring_up_to_date, dispatch_uid="argonauth.mfa.bring_up_to_date")


class MFAAdapter(DefaultMFAAdapter):
    """Second factors encrypted under ARGONAUTH_MFA_KEY: see the top of this file."""

    def encrypt(self, text):
        return seal(text)

    def decrypt(self, encrypted_text):
        return read(encrypted_text)[0]
