"""Where the fourth round's lots meet: what the lead put right at the merge."""
import pytest
from django.conf import settings

from tests.helpers import make_user
from tests.test_pass4_signin import DAY, _signed_in_with_a_code, later

pytestmark = pytest.mark.django_db


def test_a_session_ended_for_being_idle_past_a_staff_length_is_told_that_and_not_a_guess():
    """W-12 signs such a session out; the page after it used to say "because your password
    was changed or this browser was signed out from another one", which was not so."""
    frodo = make_user()
    browser = _signed_in_with_a_code(frodo)
    with later(31 * DAY):
        frodo.is_staff = frodo.is_superuser = True
        frodo.save()
        page = browser.get("/admin/", follow=True).content.decode()
    assert "this browser had not been used for a while" in page
    assert "your password was changed" not in page


def test_the_privacy_page_says_who_is_told_what_and_names_no_built_in_address(client):
    """Decisions 11 (and its amendment), 13 and 14, and W-21, on the one page they share."""
    page = client.get("/privacy/").content.decode()
    for said in (
        "the Council sites you have signed in to, or where an old account of yours has been linked, are told",
        "Nothing is sent about an account before its email address is confirmed",
        "the sites are told only that it changed",
        "It lasts a year from the last time you signed in with this browser",
        "you can forget it at any time on the Sessions page",
        "An admin can also delete an account outright",
        f'href="mailto:{settings.CONTACT_EMAIL}"',
    ):
        assert said in page, said
    assert "One cookie stays after you sign out" not in page and "lotrtcgpc" not in page
