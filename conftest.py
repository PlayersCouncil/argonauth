"""For every test under this folder (the unit tests and the audit checks alike)."""
import pytest


@pytest.fixture(autouse=True)
def _mail_sent_by_the_end_of_its_test():
    """Mail handed to the sending thread during a test (argonauth/mailout.py: with a backend
    that talks to a relay, it is sent after the response) is sent before the test ends, so
    that it never arrives in the next test's outbox."""
    yield
    from argonauth import mailout

    assert mailout.wait_until_sent(timeout=30), "mail handed on during this test was still not sent after 30 seconds"
