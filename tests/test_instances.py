"""More than one Argonauth on one machine: auth and dev-auth on the droplet (Ketura, 2026-11-23).

Each instance is its own checkout with its own docker/.env; ARGONAUTH_INSTANCE there is the
one name everything that would otherwise collide is called after.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from .test_settings import PROD, load

REPO = Path(__file__).resolve().parent.parent
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")


def test_the_compose_file_names_everything_after_the_instance():
    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    body = "\n".join(line for line in compose.splitlines() if not line.lstrip().startswith("#"))
    instance = "${ARGONAUTH_INSTANCE:-argonauth}"
    assert f"\nname: {instance}\n" in body
    assert re.findall(r"container_name: (.+)", body) == [
        f"{instance}_init", instance, f"{instance}_jobs", f"{instance}_db", f"{instance}_mail"
    ]
    assert f"image: {instance}:local" in body
    # Nothing to edit for a second instance: no network, subnet or address is written down
    assert not re.search(r"^networks:|ipv4_address|subnet", body, re.M)
    # Host ports all come from .env
    assert re.findall(r'- "127\.0\.0\.1:(\$\{[^}]+\}):\d+"', body) == [
        "${ARGONAUTH_PORT}", "${ARGONAUTH_DB_PORT}", "${ARGONAUTH_MAIL_PORT:-1631}"
    ]
    for example in (".env.local.example", ".env.prod.example"):
        assert "\nARGONAUTH_INSTANCE=argonauth\n" in (REPO / "docker" / example).read_text()


def cookie_names(**env):
    code = ("import django; from django.conf import settings; django.setup(); "
            "print(settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME, settings.LANGUAGE_COOKIE_NAME)")
    full = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **PROD, **env}
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO / "app", env=full, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout.split()


def test_a_named_instance_has_its_own_cookies_and_the_ordinary_one_the_ordinary_names():
    """Browsers ignore the port: two instances on localhost would otherwise sign each other out."""
    # Over https the session and CSRF cookies are "__Host-" cookies as well (tests/test_audit_deploy.py)
    assert cookie_names() == ["__Host-sessionid", "__Host-csrftoken", "django_language"]
    assert cookie_names(ARGONAUTH_INSTANCE="argonauth") == ["__Host-sessionid", "__Host-csrftoken", "django_language"]
    assert cookie_names(ARGONAUTH_INSTANCE="argonauth_dev") == [
        "__Host-argonauth_dev_sessionid", "__Host-argonauth_dev_csrftoken", "argonauth_dev_language"
    ]


@pytest.mark.parametrize("bad", ["Argonauth Dev", "dev-auth", "1dev", "a" * 40])
def test_an_instance_name_docker_could_not_use_is_refused(bad):
    refused = load({**PROD, "ARGONAUTH_INSTANCE": bad})
    assert refused.returncode != 0 and "ARGONAUTH_INSTANCE" in refused.stderr


@pytest.fixture
def checkouts(tmp_path):
    """Two checkouts as on the droplet: /srv/argonauth and /srv/argonauth_dev."""
    made = {}
    for name, port, host in (("argonauth", "1630", "auth"), ("argonauth_dev", "1640", "dev-auth")):
        root = tmp_path / name
        shutil.copytree(REPO / "deploy", root / "deploy")
        env = (REPO / "docker" / ".env.prod.example").read_text()
        env = re.sub(r"(?m)^ARGONAUTH_INSTANCE=.*", f"ARGONAUTH_INSTANCE={name}", env)
        env = re.sub(r"(?m)^ARGONAUTH_PORT=\S*", f"ARGONAUTH_PORT={port}", env)
        env = re.sub(r"(?m)^ARGONAUTH_SITE_URL=.*", f"ARGONAUTH_SITE_URL=https://{host}.example.org", env)
        env = re.sub(r"(?m)^ARGONAUTH_NGINX_SSL_SNIPPET=.*", "ARGONAUTH_NGINX_SSL_SNIPPET=snippets/ssl-example.org.conf", env)
        (root / "docker").mkdir()
        (root / "docker" / ".env").write_text(env)
        made[name] = root
    return made


def run(root, script, *args):
    done = subprocess.run(["sh", str(root / "deploy" / script), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@needs_sh
def test_each_instance_gets_its_own_cron_file_log_and_backups(checkouts):
    main = run(checkouts["argonauth"], "install.sh", "--show")
    dev = run(checkouts["argonauth_dev"], "install.sh", "--show")
    assert "=== /etc/cron.d/argonauth\n" in main and "=== /etc/logrotate.d/argonauth\n" in main
    assert "=== /etc/nginx/sites-available/auth.example.org.conf" in main
    assert "=== /etc/cron.d/argonauth_dev\n" in dev and "=== /etc/logrotate.d/argonauth_dev\n" in dev
    assert "=== /etc/nginx/sites-available/dev-auth.example.org.conf" in dev
    assert f"{checkouts['argonauth_dev']}/deploy/backup.sh >> /var/log/argonauth_dev-cron.log" in dev
    assert f"=== {checkouts['argonauth_dev']}/docker/secrets/backup-passphrase" in dev
    # The host's timer runs the backup and nothing else (the other jobs: app/jobs.py), and
    # nothing of the main instance is in the dev one's
    jobs = [line for line in dev.splitlines() if re.match(r"\d", line)]
    assert len(jobs) == 1
    for job in jobs:
        assert not re.search(r"argonauth(?!_dev)", job.replace(str(checkouts["argonauth_dev"]), "")), job


@needs_sh
def test_each_instance_gets_its_own_nginx_site_with_nothing_shared(checkouts):
    main = run(checkouts["argonauth"], "nginx-conf.sh")
    dev = run(checkouts["argonauth_dev"], "nginx-conf.sh")
    assert not re.search(r"@[A-Z_]+@", main + dev)  # every placeholder filled

    def facts(conf):
        return (re.findall(r"server_name (\S+);", conf), sorted(set(re.findall(r"proxy_pass (\S+);", conf))),
                re.findall(r"alias (\S+);", conf), sorted(set(re.findall(r"zone=(\w+)", conf))),
                sorted(set(re.findall(r"\$(\w+_static_expires)", conf))))

    assert facts(main) == (["auth.example.org"], ["http://127.0.0.1:1630", "http://127.0.0.1:1630$request_uri"], [f"{checkouts['argonauth']}/docker/static/"],
                           ["argonauth_connections", "argonauth_entrance", "argonauth_general", "argonauth_link_api", "argonauth_token",
                            "argonauth_waiting"], ["argonauth_static_expires"])
    assert facts(dev) == (["dev-auth.example.org"], ["http://127.0.0.1:1640", "http://127.0.0.1:1640$request_uri"], [f"{checkouts['argonauth_dev']}/docker/static/"],
                          ["argonauth_dev_connections", "argonauth_dev_entrance", "argonauth_dev_general", "argonauth_dev_link_api",
                           "argonauth_dev_token", "argonauth_dev_waiting"],
                          ["argonauth_dev_static_expires"])


@needs_sh
def test_the_nginx_file_is_not_written_for_an_address_that_is_not_https(checkouts):
    env = checkouts["argonauth"] / "docker" / ".env"
    env.write_text(env.read_text().replace("https://auth.example.org", "http://localhost:1630"))
    done = subprocess.run(["sh", str(checkouts["argonauth"] / "deploy" / "nginx-conf.sh")], capture_output=True, text=True)
    assert done.returncode == 1 and "ARGONAUTH_SITE_URL" in done.stderr and done.stdout == ""
