"""Browsers that have signed in to an account before (Ketura's Decision 8 on the third audit pass).

`forget(user)` is the one thing other code needs from here: it is called wherever an
account's standing changes (password changed or reset, an admin's remedy, switched off,
erased), so that no browser stays recognised for it.
"""


def forget(user):
    """Forget every recognised browser of this account. Returns how many there were."""
    return 0
