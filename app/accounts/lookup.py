"""Finding the one account an admin command means, by ID, username or email address.

The database treats FRODO, frodó and frodo as the same word; a command that removes
someone's two-factor or erases them must not (audit R-40). Candidates come from the
database and are then compared here, ignoring only upper and lower case.
"""
import uuid

from .models import User


def accounts_matching(who):
    try:
        return list(User.objects.filter(pk=uuid.UUID(who)))
    except ValueError:
        pass
    wanted = who.lower()
    found = {user.pk: user for user in User.objects.filter(username__iexact=who) if user.username.lower() == wanted}
    for user in User.objects.filter(emailaddress__email__iexact=who).distinct():
        if any(email.lower() == wanted for email in user.emailaddress_set.values_list("email", flat=True)):
            found[user.pk] = user
    return list(found.values())
