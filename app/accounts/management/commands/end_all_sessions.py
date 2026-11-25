"""Sign everybody out, everywhere, at once.

    docker exec argonauth python manage.py end_all_sessions --yes

For after a secret key has leaked (deploy/README.md, "Changing The Secret Keys"), or
anything else that means no session open now can be trusted. Deletes every signed-in
session (and the "where you're signed in" list), every token issued to an app, and every
recognised browser (accounts/recognised.py). People
keep their accounts, passwords and second factors; they sign in again. Apps keep their own
sessions, which this cannot reach.
"""
from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from allauth.idp.oidc.models import Token
from allauth.usersessions.models import UserSession

from accounts import recognised


class Command(BaseCommand):
    help = "End every session and delete every app token: everybody signs in again"

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")

    def handle(self, *args, **options):
        if not options["yes"]:
            if input("Sign everybody out, everywhere? Type yes: ") != "yes":
                raise CommandError("Not confirmed; nothing changed.")
        with transaction.atomic():
            sessions = Session.objects.all().delete()[0]
            UserSession.objects.all().delete()
            tokens = Token.objects.all().delete()[0]
            browsers = recognised.forget_all()
        self.stdout.write(
            f"end_all_sessions: {sessions} session(s) ended, {tokens} app token(s) deleted, "
            f"{browsers} recognised browser(s) forgotten. Everybody signs in again."
        )
