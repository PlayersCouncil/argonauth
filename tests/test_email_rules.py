"""The database itself refuses the two things allauth's email rules forbid,
on whichever database the suite is running against (CI: MariaDB)."""
import pytest
from django.db import IntegrityError, transaction

from allauth.account.models import EmailAddress

from .helpers import make_user

pytestmark = pytest.mark.django_db


def test_a_verified_address_cannot_be_verified_on_a_second_account():
    make_user("frodo")  # frodo@example.com, verified
    sam = make_user("sam")
    EmailAddress.objects.create(user=sam, email="frodo@example.com", verified=False, primary=False)  # allowed
    with pytest.raises(IntegrityError), transaction.atomic():
        EmailAddress.objects.filter(user=sam, email="frodo@example.com").update(verified=True)


def test_any_number_of_accounts_may_hold_an_address_unverified():
    for name in ("sam", "merry", "pippin"):
        EmailAddress.objects.create(user=make_user(name), email="shared@example.com", verified=False, primary=False)


def test_an_account_cannot_have_two_primary_addresses():
    frodo = make_user("frodo")
    with pytest.raises(IntegrityError), transaction.atomic():
        EmailAddress.objects.create(user=frodo, email="second@example.com", verified=True, primary=True)


def test_an_account_may_have_several_addresses_one_of_them_primary():
    frodo = make_user("frodo")
    EmailAddress.objects.create(user=frodo, email="second@example.com", verified=True, primary=False)
    EmailAddress.objects.create(user=frodo, email="third@example.com", verified=False, primary=False)
    assert frodo.emailaddress_set.filter(primary=True).count() == 1
