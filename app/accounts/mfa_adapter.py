import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings

from allauth.mfa.adapter import DefaultMFAAdapter

PREFIX = "enc1:"


def _fernet():
    keys = [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    return MultiFernet([
        Fernet(base64.urlsafe_b64encode(hashlib.sha256(f"argonauth.mfa.secret\0{key}".encode()).digest())) for key in keys
    ])


class MFAAdapter(DefaultMFAAdapter):
    """Authenticator secrets and recovery-code seeds are encrypted in the database.

    allauth stores them as they are unless told otherwise, so one copy of the database (a
    nightly dump, say) held a working second factor for every account (audit R-06). The
    key comes from ARGONAUTH_SECRET_KEY, which lives in docker/.env and not in the
    database. Changing that key: put the old one in ARGONAUTH_SECRET_KEY_OLD first, or
    nobody's two-factor can be read any more (deploy/README.md, "Changing The Secret Key").
    """

    def encrypt(self, text):
        return PREFIX + _fernet().encrypt(text.encode()).decode()

    def decrypt(self, encrypted_text):
        if not encrypted_text.startswith(PREFIX):
            return encrypted_text  # stored before this existed (a dev database)
        try:
            return _fernet().decrypt(encrypted_text[len(PREFIX):].encode()).decode()
        except InvalidToken:
            raise ValueError("A two-factor secret cannot be read: has ARGONAUTH_SECRET_KEY changed? See deploy/README.md.")
