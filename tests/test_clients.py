import io

import pytest
from django.core.management import CommandError, call_command

from allauth.idp.oidc.models import Client

from accounts.models import User
from links.models import Link

pytestmark = pytest.mark.django_db


def run(*args):
    out = io.StringIO()
    call_command(*args, stdout=out)
    return out.getvalue()


def test_client_save_shows_the_secret_once_and_stores_it_hashed():
    out = run(
        "client", "save", "gemp", "--name", "Gemp", "--system", "gemp", "--visible", "gemp",
        "--redirect-uri", "https://play.lotrtcgpc.net/gemp-lotr-server/argonauth/callback",
    )
    secret = out.split("stored hashed): ")[1].strip()
    client = Client.objects.get(pk="gemp")
    assert secret not in client.secret and client.check_secret(secret)
    assert client.skip_consent is True
    assert client.argonauth.system == "gemp" and client.argonauth.visible_systems == {"gemp": "all"}
    assert "links" in client.get_scopes()


def test_client_save_again_keeps_the_secret_and_replaces_the_settings():
    out = run("client", "save", "redbook", "--name", "Red Book", "--redirect-uri", "https://a.example/cb")
    secret = out.split("stored hashed): ")[1].strip()
    out = run(
        "client", "save", "redbook", "--name", "Red Book", "--redirect-uri", "https://b.example/cb",
        "--visible", "tlhh", "--visible", "cc", "--visible", "gemp:primary",
    )
    assert "Secret unchanged" in out
    client = Client.objects.get(pk="redbook")
    assert client.check_secret(secret)
    assert client.get_redirect_uris() == ["https://b.example/cb"]
    assert client.argonauth.visible_systems == {"tlhh": "all", "cc": "all", "gemp": "primary"}
    assert client.argonauth.system == ""


def test_rotate_secret_invalidates_the_old_one():
    old = run("client", "save", "wiki", "--name", "Wiki", "--redirect-uri", "https://a.example/cb").split("hashed): ")[1].strip()
    new = run("client", "rotate-secret", "wiki").split("hashed): ")[1].strip()
    client = Client.objects.get(pk="wiki")
    assert client.check_secret(new) and not client.check_secret(old)


def test_client_list_shows_no_secrets():
    secret = run("client", "save", "wiki", "--name", "Wiki", "--redirect-uri", "https://a.example/cb").split("hashed): ")[1].strip()
    listing = run("client", "list")
    assert "wiki" in listing and "https://a.example/cb" in listing
    assert secret not in listing and Client.objects.get().secret not in listing


def test_unknown_visible_system_is_refused():
    with pytest.raises(CommandError):
        run("client", "save", "x", "--name", "X", "--redirect-uri", "https://a.example/cb", "--visible", "myspace")


def test_seed_dev_refuses_outside_local_mode(settings):
    settings.LOCAL = False
    with pytest.raises(CommandError):
        run("seed_dev")
    assert not User.objects.exists()


def test_seed_dev_is_repeatable(settings):
    settings.LOCAL = True
    run("seed_dev")
    counts = (User.objects.count(), Link.objects.count(), Client.objects.count())
    run("seed_dev")
    assert counts == (User.objects.count(), Link.objects.count(), Client.objects.count()) == (4, 5, 3)
    frodo = User.objects.get(username="frodo")
    assert frodo.links.filter(system="gemp", is_primary=True).count() == 1
