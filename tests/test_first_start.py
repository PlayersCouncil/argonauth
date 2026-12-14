"""Starting the container is the whole of setting an installation up: what `manage.py
prepare` does at every start (migrations, the signing key, reserved names, the apps and
the first admin that docker/.env declares), the scheduled jobs' container, and the one
address for the mail server."""
import io
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command

from .helpers import PASSWORD, make_user
from .test_settings import PROD, load

pytestmark = pytest.mark.django_db
REPO = Path(__file__).resolve().parent.parent
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")
PRINT = "import django; from django.conf import settings as s; django.setup(); print({})"

REDBOOK = {
    "client_id": "redbook", "name": "RedBook", "secret": "r" * 40, "site": "redbook", "system": "",
    "redirect_uris": ["https://redbook.example.org/login/callback"],
    "post_logout_uris": ["https://redbook.example.org/"],
    "visible": {"tlhh": "all", "cc": "all", "gemp": "primary"},
}


def prepare():
    out = io.StringIO()
    call_command("prepare", stdout=out)
    return out.getvalue()


@pytest.fixture
def secrets_folder(settings, tmp_path):
    settings.SIGNING_KEY_FILE = tmp_path / "oidc_signing_key.pem"
    return tmp_path


# --- The mail server, as one address ----------------------------------------------------------

@pytest.mark.parametrize("url, expected", [
    ("smtp://smtp.example.org", "smtp.example.org 587 '' '' True False"),
    ("smtp://accounts%40example.org:p%40ss%3Aw%2Frd@smtp.example.org:2525", "smtp.example.org 2525 'accounts@example.org' 'p@ss:w/rd' True False"),
    ("smtps://user:pw@smtp.example.org", "smtp.example.org 465 'user' 'pw' False True"),
])
def test_the_mail_server_is_one_address(url, expected):
    out = load({**PROD, "ARGONAUTH_EMAIL_URL": url}, PRINT.format(
        "s.EMAIL_HOST, s.EMAIL_PORT, repr(s.EMAIL_HOST_USER), repr(s.EMAIL_HOST_PASSWORD), s.EMAIL_USE_TLS, s.EMAIL_USE_SSL"))
    assert out.stdout.strip() == expected, out.stderr


@pytest.mark.parametrize("url", ["smtp.example.org", "http://smtp.example.org", "smtp://", "smtp://host/path", "smtp://host:port", "smtp://host?tls=no"])
def test_a_mail_address_that_is_not_one_is_refused_by_name(url):
    refused = load({**PROD, "ARGONAUTH_EMAIL_URL": url})
    assert refused.returncode != 0 and "ARGONAUTH_EMAIL_URL must look like smtp://" in refused.stderr


def test_only_a_dev_machines_mail_catcher_is_spoken_to_without_tls():
    local = {**PROD, "ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": "http://localhost:1630"}
    tls = PRINT.format("s.EMAIL_USE_TLS")
    assert load({**local, "ARGONAUTH_EMAIL_URL": "smtp://mailpit:1025"}, tls).stdout.strip() == "False"
    # A password is never sent in the clear, dev machine or not
    assert load({**local, "ARGONAUTH_EMAIL_URL": "smtp://me:pw@smtp.example.org"}, tls).stdout.strip() == "True"
    assert load({**PROD, "ARGONAUTH_EMAIL_URL": "smtp://relay.internal:25"}, tls).stdout.strip() == "True"


# --- The signing key ----------------------------------------------------------------------------

def test_a_new_installation_makes_its_signing_key_at_the_first_start(secrets_folder, settings):
    settings.LOCAL = False
    said = prepare()
    key = secrets_folder / "oidc_signing_key.pem"
    assert key.read_text().startswith("-----BEGIN") and "Created" in said
    before = key.read_text()
    prepare()
    assert key.read_text() == before  # never replaced


def test_accounts_without_a_key_are_a_mislaid_secrets_folder_and_no_key_is_made(secrets_folder, settings):
    settings.LOCAL = False
    make_user("frodo")
    with pytest.raises(CommandError, match="already has accounts"):
        prepare()
    assert not (secrets_folder / "oidc_signing_key.pem").exists()


def test_prepare_loads_the_reserved_names(secrets_folder):
    from accounts.models import ReservedName

    prepare()
    assert ReservedName.objects.filter(name="moderator").exists()
    count = ReservedName.objects.count()
    prepare()
    assert ReservedName.objects.count() == count


# --- The apps docker/.env declares --------------------------------------------------------------

def test_a_declared_app_is_registered_then_left_alone_then_follows_a_changed_secret(secrets_folder, settings):
    from allauth.idp.oidc.models import Client

    settings.DECLARED_CLIENTS = [dict(REDBOOK)]
    assert "app 'redbook' (RedBook): registered" in prepare()
    client = Client.objects.get(pk="redbook")
    assert client.check_secret("r" * 40) and client.get_redirect_uris() == REDBOOK["redirect_uris"]
    assert client.argonauth.site == "redbook" and client.argonauth.visible_systems == REDBOOK["visible"]
    assert "links" in client.get_scopes()
    stored = client.secret

    assert "app 'redbook' (RedBook): up to date" in prepare()
    assert Client.objects.get(pk="redbook").secret == stored  # an unchanged secret is not hashed anew

    settings.DECLARED_CLIENTS = [{**REDBOOK, "secret": "s" * 40, "redirect_uris": ["https://redbook.example.org/new/callback"]}]
    assert "updated, with a new secret" in prepare()
    client = Client.objects.get(pk="redbook")
    assert client.check_secret("s" * 40) and not client.check_secret("r" * 40)
    assert client.get_redirect_uris() == ["https://redbook.example.org/new/callback"]


def test_what_a_declaration_leaves_out_is_kept_and_a_start_says_when_it_changed_something(secrets_folder, settings):
    from allauth.idp.oidc.models import Client

    from oidc.clients import save_client

    save_client(client_id="redbook", name="RedBook", secret="r" * 40, redirect_uris=REDBOOK["redirect_uris"],
                post_logout_uris=["https://redbook.example.org/bye"], site="redbook", system="", visible=REDBOOK["visible"])
    settings.DECLARED_CLIENTS = [{**REDBOOK, "post_logout_uris": None}]
    assert "app 'redbook' (RedBook): up to date" in prepare()
    assert Client.objects.get(pk="redbook").get_post_logout_redirect_uris() == ["https://redbook.example.org/bye"]
    settings.DECLARED_CLIENTS = [dict(REDBOOK)]
    said = prepare()
    assert "app 'redbook' (RedBook): updated\n" in said and "new secret" not in said
    assert Client.objects.get(pk="redbook").get_post_logout_redirect_uris() == REDBOOK["post_logout_uris"]


def test_an_app_that_is_not_declared_is_not_touched(secrets_folder, settings):
    from allauth.idp.oidc.models import Client

    from oidc.clients import save_client

    _, secret = save_client(client_id="redbook-dev", name="RedBook (dev)", redirect_uris=["https://redbook-dev.example.org/login/callback"])
    settings.DECLARED_CLIENTS = [dict(REDBOOK)]
    prepare()
    assert Client.objects.get(pk="redbook-dev").check_secret(secret)
    settings.DECLARED_CLIENTS = []
    prepare()
    assert set(Client.objects.values_list("pk", flat=True)) == {"redbook", "redbook-dev"}


def test_a_declared_app_with_an_address_that_cannot_be_registered_stops_the_start(secrets_folder, settings):
    settings.DECLARED_CLIENTS = [{**REDBOOK, "redirect_uris": ["http://redbook.example.org/login/callback"]}]
    with pytest.raises(CommandError, match=r"ARGONAUTH_CLIENT_\*.*must be https"):
        prepare()


def test_docker_env_declares_an_app_by_its_redirect_address_and_secret():
    declared = PRINT.format("[(c['client_id'], c['name'], c['site'], c['redirect_uris'], c['post_logout_uris']) for c in s.DECLARED_CLIENTS]")
    env = {
        **PROD,
        "ARGONAUTH_CLIENT_REDBOOK_SECRET": "r" * 40,
        "ARGONAUTH_CLIENT_REDBOOK_REDIRECT_URI": "https://redbook.example.org/login/callback",
        "ARGONAUTH_CLIENT_REDBOOK_POST_LOGOUT_URI": "https://redbook.example.org/",
        # A secret alone is a block still commented out but for its filled-in secret: not declared
        "ARGONAUTH_CLIENT_GEMP_SECRET": "g" * 40,
    }
    out = load(env, declared)
    assert out.stdout.strip() == "[('redbook', 'RedBook', 'redbook', ['https://redbook.example.org/login/callback'], ['https://redbook.example.org/'])]", out.stderr
    assert "'redbook-dev'" in load({**env, "ARGONAUTH_CLIENT_REDBOOK_ID": "redbook-dev"}, declared).stdout
    # Left out, the after-sign-out address is whatever is registered already
    del env["ARGONAUTH_CLIENT_REDBOOK_POST_LOGOUT_URI"]
    assert "['https://redbook.example.org/login/callback'], None)]" in load(env, declared).stdout
    twice = load({**env, "ARGONAUTH_CLIENT_GEMP_REDIRECT_URI": "https://gemp.example.org/cb", "ARGONAUTH_CLIENT_GEMP_ID": "redbook"})
    assert twice.returncode != 0 and "same ID" in twice.stderr


@pytest.mark.parametrize("change, said", [
    ({"ARGONAUTH_CLIENT_REDBOOK_SECRET": ""}, "ARGONAUTH_CLIENT_REDBOOK_SECRET must be too"),
    ({"ARGONAUTH_CLIENT_REDBOOK_SECRET": "short"}, "at least 32 characters"),
    ({"ARGONAUTH_NOTIFY_URL_REDBOOK": "https://redbook.example.org/api/argonauth/v1", "ARGONAUTH_NOTIFY_SECRET_REDBOOK": "r" * 40},
     "two different values"),
])
def test_a_declared_app_needs_a_real_secret_of_its_own(change, said):
    env = {**PROD, "ARGONAUTH_CLIENT_REDBOOK_SECRET": "r" * 40,
           "ARGONAUTH_CLIENT_REDBOOK_REDIRECT_URI": "https://redbook.example.org/login/callback", **change}
    refused = load(env)
    assert refused.returncode != 0 and said in refused.stderr


# --- The first admin ----------------------------------------------------------------------------

def link_in(said):
    return re.search(r"https?://\S+(/accounts/password/reset/key/\S+)", said).group(1)


def test_the_first_admin_is_made_at_start_and_chooses_a_password_at_the_link_in_the_log(secrets_folder, settings, client):
    from allauth.account.models import EmailAddress

    from accounts.models import User

    settings.FIRST_ADMIN = {"username": "gandalf", "email": "gandalf@example.org"}
    said = prepare()
    assert "The first admin, 'gandalf', has been made." in said
    admin = User.objects.get(username="gandalf")
    assert admin.is_staff and admin.is_superuser and not admin.has_usable_password()
    assert EmailAddress.objects.filter(user=admin, email="gandalf@example.org", verified=True, primary=True).exists()

    # Not chosen yet: the next start gives a fresh link, and makes no second account
    again = prepare()
    assert "has not chosen a password yet" in again and User.objects.filter(is_staff=True).count() == 1

    page = client.get(link_in(again), follow=True)
    assert page.status_code == 200
    done = client.post(page.redirect_chain[-1][0], {"password1": PASSWORD, "password2": PASSWORD})
    assert done.status_code == 302, done.content.decode()[:500]
    admin.refresh_from_db()
    assert admin.check_password(PASSWORD)
    # The link worked once
    assert "password1" not in client.get(link_in(again), follow=True).content.decode()
    # And with a password chosen, a start has nothing more to say about it
    assert "first admin" not in prepare()


def test_once_there_is_an_admin_the_two_lines_are_never_acted_on_again(secrets_folder, settings):
    from accounts.models import User

    call_command("create_admin", "elrond", "elrond@example.org", "--password", PASSWORD, stdout=io.StringIO())
    settings.FIRST_ADMIN = {"username": "gandalf", "email": "gandalf@example.org"}
    assert "first admin" not in prepare()
    assert not User.objects.filter(username="gandalf").exists()


@pytest.mark.parametrize("wanted, said", [
    ({"username": "gandalf", "email": "frodo@example.com"}, "already belongs to an account"),
    ({"username": "admin", "email": "gandalf@example.org"}, r"ARGONAUTH_ADMIN_\*"),  # a reserved word
])
def test_a_first_admin_that_cannot_be_made_stops_the_start_and_says_why(secrets_folder, settings, wanted, said):
    from accounts.models import User

    settings.LOCAL = True  # there are accounts already: only the admin is in question here
    make_user("frodo")
    settings.FIRST_ADMIN = wanted
    with pytest.raises(CommandError, match=said):
        prepare()
    assert not User.objects.filter(is_staff=True).exists()


def test_an_account_that_already_has_the_name_is_never_made_an_admin_and_the_site_still_starts(secrets_folder, settings):
    from accounts.models import User

    settings.LOCAL = True
    make_user("frodo")
    settings.FIRST_ADMIN = {"username": "Frodo", "email": "other@example.org"}
    said = prepare()
    assert "This installation has no admin" in said and "'frodo'" in said and "/password/reset/" not in said
    assert not User.objects.filter(is_staff=True).exists()


def test_the_two_lines_act_again_only_when_no_admin_is_left(secrets_folder, settings):
    from accounts.models import User

    settings.FIRST_ADMIN = {"username": "gandalf", "email": "gandalf@example.org"}
    prepare()
    first = User.objects.get(username="gandalf")
    first.set_password(PASSWORD)
    first.save()
    assert "first admin" not in prepare()
    first.is_staff = first.is_superuser = False
    first.save()
    # Nobody can open the admin now, and the name is taken by an account that is not one
    assert "This installation has no admin" in prepare()
    assert not User.objects.filter(is_staff=True).exists()


def test_the_first_admin_is_named_by_two_lines_that_go_together():
    named = PRINT.format("s.FIRST_ADMIN")
    both = load({**PROD, "ARGONAUTH_ADMIN_USERNAME": "gandalf", "ARGONAUTH_ADMIN_EMAIL": "Gandalf@Example.org"}, named)
    assert both.stdout.strip() == "{'username': 'gandalf', 'email': 'gandalf@example.org'}", both.stderr
    assert load(PROD, named).stdout.strip() == "None"
    half = load({**PROD, "ARGONAUTH_ADMIN_USERNAME": "gandalf"})
    assert half.returncode != 0 and "go together" in half.stderr


# --- The container's start, and the jobs' container ---------------------------------------------

def test_the_entrypoint_prepares_before_it_serves_and_asks_for_nothing_by_hand():
    entrypoint = (REPO / "docker" / "entrypoint.sh").read_text()
    assert entrypoint.index("python manage.py prepare") < entrypoint.index("collectstatic") < entrypoint.index("exec gunicorn")
    # No step is left for a person: nothing is switched on by a setting, nothing is only checked
    assert "AUTO_MIGRATE" not in entrypoint and "migrate --check" not in entrypoint


def test_the_compose_file_prepares_the_folders_and_runs_the_jobs():
    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    init = compose[compose.index("\n  argonauth_init:"):compose.index("\n  argonauth:\n")]
    # The one container that starts as root can change who owns the two folders and nothing else
    assert 'user: "0:0"' in init and "cap_add: [CHOWN, FOWNER, DAC_READ_SEARCH]" in init
    assert "network_mode: none" in init and "environment: {}" in init
    assert "chown -R 10001:10001 /srv/static" in init and "chown 10001:10001 /srv/secrets" in init
    # A key put back from a copy is handed over too; the backup passphrase stays root's
    assert "! -name 'backup-passphrase*' -exec chown -h 10001:10001" in init
    # The site and its jobs share the folder their one lock is in (accounts/notices.py)
    assert compose.count("- run:/srv/run") == 2 and "ARGONAUTH_RUN_DIR: /srv/run" in compose
    app = compose[compose.index("\n  argonauth:\n"):compose.index("\n  argonauth_jobs:")]
    assert re.search(r"argonauth_init:\n\s+condition: service_completed_successfully", app)
    jobs = compose[compose.index("\n  argonauth_jobs:"):compose.index("\n  argonauth_db:")]
    assert 'command: ["python", "jobs.py"]' in jobs
    assert re.search(r"argonauth:\n\s+condition: service_healthy", jobs)  # the database is migrated first
    assert '"/srv/app/jobs.py", "--alive"' in jobs
    # All three are the one image, as hardened as each other
    shared = compose[compose.index("\nx-app: &app"):compose.index("\nservices:")]
    for line in ('user: "10001:10001"', "read_only: true", "cap_drop: [ALL]", "no-new-privileges:true"):
        assert line in shared
    assert compose.count("<<: *app") == 3


def test_every_setting_in_the_examples_reaches_the_container_that_reads_it():
    """A setting must be in the compose file's list as well as in the examples: one that is
    only in docker/.env never reaches the app."""
    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    handed_on = set(re.findall(r"\$\{([A-Z_]+)", compose))
    read_on_the_host = re.compile(r"ARGONAUTH_(NGINX|BACKUP)_")  # deploy/install.sh, deploy/backup.sh
    for example in (".env.local.example", ".env.prod.example"):
        names = set(re.findall(r"(?m)^#?([A-Z][A-Z0-9_]+)=", (REPO / "docker" / example).read_text()))
        missing = {name for name in names if name not in handed_on and not read_on_the_host.match(name)}
        assert missing == {"COMPOSE_PROFILES"}, (example, missing)


def test_the_jobs_run_at_their_times():
    sys.path.insert(0, str(REPO / "app"))
    try:
        import jobs
    finally:
        sys.path.pop(0)
    at = datetime(2026, 12, 11, 4, 15, 30, tzinfo=timezone.utc)
    assert jobs.next_run(("every", 300), at) == datetime(2026, 12, 11, 4, 20, 30, tzinfo=timezone.utc)
    assert jobs.next_run(("daily", 4, 20), at) == datetime(2026, 12, 11, 4, 20, tzinfo=timezone.utc)
    assert jobs.next_run(("daily", 4, 10), at) == datetime(2026, 12, 12, 4, 10, tzinfo=timezone.utc)
    # A daily job that has just run at its time is next due tomorrow, not again at once
    assert jobs.next_run(("daily", 4, 10), datetime(2026, 12, 11, 4, 10, tzinfo=timezone.utc)) == datetime(2026, 12, 12, 4, 10, tzinfo=timezone.utc)
    # Every job is a management command that exists
    from django.core.management import get_commands

    assert {name for name, _, _ in jobs.JOBS} == {"send_notices", "prune_unverified", "housekeeping"}
    assert {name for name, _, _ in jobs.JOBS} <= set(get_commands())


def test_the_jobs_container_says_whether_it_is_alive(tmp_path):
    alive = tmp_path / "alive"
    env = {"PATH": os.environ["PATH"], "ARGONAUTH_JOBS_ALIVE_FILE": str(alive)}
    check = [sys.executable, str(REPO / "app" / "jobs.py"), "--alive"]
    assert subprocess.run(check, env=env).returncode == 1
    alive.touch()
    assert subprocess.run(check, env=env).returncode == 0
    os.utime(alive, (0, 0))
    assert subprocess.run(check, env=env).returncode == 1


# --- deploy/new-env.sh --------------------------------------------------------------------------

@needs_sh
def test_new_env_fills_in_every_secret_an_installation_makes_up_for_itself(tmp_path):
    root = tmp_path / "argonauth"
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker").mkdir()
    shutil.copy(REPO / "docker" / ".env.prod.example", root / "docker")
    done = subprocess.run(["sh", str(root / "deploy" / "new-env.sh")], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    written = root / "docker" / ".env"
    assert written.stat().st_mode & 0o777 == 0o600
    values = dict(re.findall(r"(?m)^#?([A-Z][A-Z0-9_]+)=(.*)$", written.read_text()))
    made = ["ARGONAUTH_SECRET_KEY", "ARGONAUTH_MFA_KEY", "MARIADB_ROOT_PASSWORD", "MARIADB_PASSWORD",
            "ARGONAUTH_CLIENT_REDBOOK_SECRET", "ARGONAUTH_NOTIFY_SECRET_REDBOOK",
            "ARGONAUTH_CLIENT_GEMP_SECRET", "ARGONAUTH_NOTIFY_SECRET_GEMP"]
    for name in made:
        assert re.fullmatch(r"[A-Za-z0-9]{64}", values[name]), name
    assert len({values[name] for name in made}) == len(made)
    # Nothing else was filled in: what is a person's to say stays blank, what is a provider's too
    for name in ("ARGONAUTH_SITE_URL", "ARGONAUTH_EMAIL_URL", "ARGONAUTH_ADMIN_USERNAME", "DISCORD_CLIENT_SECRET",
                 "ARGONAUTH_BACKUP_S3_SECRET_KEY", "ARGONAUTH_SECRET_KEY_OLD", "ARGONAUTH_MFA_KEY_OLD"):
        assert values[name] == "", name
    # It never touches a file that is there
    before = written.read_text()
    again = subprocess.run(["sh", str(root / "deploy" / "new-env.sh")], capture_output=True, text=True)
    assert again.returncode == 1 and "already there" in again.stderr and written.read_text() == before


def test_the_server_example_as_new_env_leaves_it_needs_only_its_first_two_sections():
    """Filled in by new-env.sh, then given a site, an admin and a mail server, it starts."""
    example = (REPO / "docker" / ".env.prod.example").read_text()
    values = {name: value.split("#")[0].strip() for name, value in re.findall(r"(?m)^([A-Z][A-Z0-9_]+)=(.*)$", example)}
    blank = {name for name, value in values.items() if not value}
    assert {"ARGONAUTH_SITE_URL", "ARGONAUTH_ADMIN_USERNAME", "ARGONAUTH_ADMIN_EMAIL", "ARGONAUTH_EMAIL_URL",
            "ARGONAUTH_EMAIL_FROM", "ARGONAUTH_CONTACT_EMAIL", "ARGONAUTH_SECRET_KEY", "ARGONAUTH_MFA_KEY"} <= blank
    filled = {
        "ARGONAUTH_SITE_URL": "https://auth.example.org", "ARGONAUTH_ADMIN_USERNAME": "gandalf",
        "ARGONAUTH_ADMIN_EMAIL": "gandalf@example.org", "ARGONAUTH_EMAIL_URL": "smtp://u:p@smtp.example.org",
        "ARGONAUTH_EMAIL_FROM": "Accounts <accounts@example.org>", "ARGONAUTH_CONTACT_EMAIL": "accounts@example.org",
        "ARGONAUTH_SECRET_KEY": "x" * 64, "ARGONAUTH_MFA_KEY": "m" * 64, "ARGONAUTH_DB_PASSWORD": "d" * 64,
    }
    env = {name: value for name, value in {**values, **filled}.items() if name.startswith(("ARGONAUTH_", "DISCORD_", "GOOGLE_"))}
    started = load(env)
    assert started.returncode == 0, started.stderr
    # And without any one of them it does not, and names the line
    for name in ("ARGONAUTH_SITE_URL", "ARGONAUTH_EMAIL_URL", "ARGONAUTH_EMAIL_FROM", "ARGONAUTH_CONTACT_EMAIL"):
        refused = load({**env, name: ""})
        assert refused.returncode != 0 and name in refused.stderr, name
