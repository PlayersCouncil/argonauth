"""Rewrite every stored second factor under the current ARGONAUTH_MFA_KEY.

    docker exec argonauth python manage.py reencrypt_second_factors

Run after changing ARGONAUTH_MFA_KEY (with the old key in ARGONAUTH_MFA_KEY_OLD), so that
the old key can then be removed: docs/OPERATIONS.md, "Changing The Secret Keys". It also
encrypts any row still stored in the clear, and moves rows written under the old
SECRET_KEY-derived key onto the key of their own. Safe to run again: a row already
current is left alone. Exits with an error if any row could not be read, and names it.
"""
from django.core.management.base import BaseCommand, CommandError

from allauth.mfa.models import Authenticator

from accounts import mfa_adapter


class Command(BaseCommand):
    help = "Re-encrypt every authenticator secret and recovery-code seed under the current ARGONAUTH_MFA_KEY"

    def handle(self, *args, **options):
        counts = {mfa_adapter.REENCRYPTED: 0, mfa_adapter.CURRENT: 0}
        unreadable = []
        for pk, user_id, kind in Authenticator.objects.order_by("pk").values_list("pk", "user_id", "type"):
            try:
                counts[mfa_adapter.reencrypt(pk)] += 1
            except ValueError as error:
                unreadable.append(pk)
                self.stderr.write(f"row {pk} ({kind}, account {user_id}): {error}")
        self.stdout.write(
            f"reencrypt_second_factors: {counts[mfa_adapter.REENCRYPTED]} re-encrypted, "
            f"{counts[mfa_adapter.CURRENT]} already current, {len(unreadable)} unreadable"
        )
        if unreadable:
            raise CommandError(
                f"{len(unreadable)} row(s) could not be read with any configured key, and were left as they were. "
                "Keep the old key in ARGONAUTH_MFA_KEY_OLD (or ARGONAUTH_SECRET_KEY_OLD, for rows from before "
                "ARGONAUTH_MFA_KEY existed) and run this again; or remove those accounts' two-factor sign-in "
                "(remove_two_factor) so that their owners set it up anew."
            )
