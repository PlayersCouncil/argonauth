"""deploy/install.sh: the one script that sets up what an Argonauth needs from its host
(the nginx site file and the nightly backup). Run here against a stand-in /etc/nginx, with
stand-ins for nginx, systemctl and docker on the PATH."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(
    shutil.which("sh") is None or shutil.which("gpg") is None, reason="the deploy scripts are POSIX shell, and need gpg"
)


class Host:
    def __init__(self, tmp_path, instance="argonauth", host="auth.example.org"):
        self.root = tmp_path / instance
        shutil.copytree(REPO / "deploy", self.root / "deploy")
        env = (REPO / "docker" / ".env.prod.example").read_text()
        env = re.sub(r"(?m)^ARGONAUTH_INSTANCE=.*", f"ARGONAUTH_INSTANCE={instance}", env)
        env = re.sub(r"(?m)^ARGONAUTH_SITE_URL=.*", f"ARGONAUTH_SITE_URL=https://{host}", env)
        env = re.sub(r"(?m)^ARGONAUTH_NGINX_SSL_SNIPPET=.*", "ARGONAUTH_NGINX_SSL_SNIPPET=snippets/ssl-example.org.conf", env)
        (self.root / "docker").mkdir()
        (self.root / "docker" / ".env").write_text(env)
        self.nginx = tmp_path / "etc-nginx"
        for folder in ("sites-available", "sites-enabled", "snippets"):
            (self.nginx / folder).mkdir(parents=True, exist_ok=True)
        (self.nginx / "snippets" / "proxy.conf").write_text("proxy_set_header X-Real-IP $remote_addr;\n")
        (self.nginx / "snippets" / "ssl-example.org.conf").write_text("listen 443 ssl;\n")
        self.bin = tmp_path / "bin"
        self.bin.mkdir(exist_ok=True)
        self.calls = tmp_path / "calls.log"
        self.nginx_accepts = tmp_path / "nginx-accepts"
        self.nginx_accepts.touch()
        self._tool("nginx", f'echo "nginx $*" >> "{self.calls}"\n[ "$1" != -t ] || [ -e "{self.nginx_accepts}" ] || {{ echo "nginx: [emerg] no" >&2; exit 1; }}')
        self._tool("systemctl", f'echo "systemctl $*" >> "{self.calls}"')
        self._tool("docker", "exit 1")  # no container of this name belongs to another checkout
        self.cron = tmp_path / "cron.d" / instance
        self.logrotate = tmp_path / "logrotate.d" / instance
        self.cron.parent.mkdir(exist_ok=True)
        self.logrotate.parent.mkdir(exist_ok=True)
        self.site_file = self.nginx / "sites-available" / f"{host}.conf"
        self.site_link = self.nginx / "sites-enabled" / f"{host}.conf"
        self.passphrase = self.root / "docker" / "secrets" / "backup-passphrase"

    def _tool(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def install(self, *args):
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}", "ARGONAUTH_NGINX_DIR": str(self.nginx),
            "ARGONAUTH_CRON_FILE": str(self.cron), "ARGONAUTH_LOGROTATE_FILE": str(self.logrotate),
        }
        return subprocess.run(["sh", str(self.root / "deploy" / "install.sh"), *args], env=env, capture_output=True, text=True)


@pytest.fixture
def host(tmp_path):
    return Host(tmp_path)


def test_one_run_puts_the_site_on_the_web_and_schedules_the_backup(host):
    done = host.install()
    assert done.returncode == 0, done.stderr
    site = host.site_file.read_text()
    assert "server_name auth.example.org;" in site and "include snippets/ssl-example.org.conf;" in site
    assert host.site_link.is_symlink() and host.site_link.resolve() == host.site_file
    assert host.calls.read_text().splitlines() == ["nginx -t", "systemctl reload nginx"]  # checked, then reloaded
    # The only thing on the host's timer is the backup: the other jobs have a container of their own
    jobs = [line for line in host.cron.read_text().splitlines() if re.match(r"[\d*]", line)]
    assert jobs == [f"30 3 * * *  root  {host.root}/deploy/backup.sh >> /var/log/argonauth-cron.log 2>&1"]
    assert "/var/log/argonauth-cron.log {" in host.logrotate.read_text()
    assert re.fullmatch(r"[A-Za-z0-9]{64}\n", host.passphrase.read_text())
    assert host.passphrase.stat().st_mode & 0o777 == 0o600
    # It says what to keep a copy of
    assert f"{host.root}/docker/.env" in done.stdout and f"{host.root}/docker/secrets/" in done.stdout


def test_running_it_again_updates_the_files_and_keeps_the_passphrase(host):
    assert host.install().returncode == 0
    passphrase = host.passphrase.read_text()
    env = host.root / "docker" / ".env"
    env.write_text(env.read_text() + "\nARGONAUTH_NGINX_TOKEN_RATE=7\n")
    again = host.install()
    assert again.returncode == 0, again.stderr
    assert "rate=7r/s" in host.site_file.read_text()
    assert host.passphrase.read_text() == passphrase  # the dumps already made depend on it
    assert not list(host.nginx.glob("sites-available/*.before"))


def test_a_site_file_nginx_refuses_is_taken_out_again_and_nothing_else_is_installed(host):
    host.nginx_accepts.unlink()
    refused = host.install()
    assert refused.returncode == 1 and "nginx: [emerg] no" in refused.stderr and "taken out again" in refused.stderr
    assert not host.site_file.exists() and not host.site_link.is_symlink()
    assert host.calls.read_text().splitlines() == ["nginx -t"]  # never reloaded
    assert not host.cron.exists() and not host.passphrase.exists()


def test_an_update_nginx_refuses_leaves_the_file_from_before_in_place(host):
    assert host.install().returncode == 0
    before = host.site_file.read_text()
    env = host.root / "docker" / ".env"
    env.write_text(env.read_text() + "\nARGONAUTH_NGINX_TOKEN_RATE=7\n")
    host.nginx_accepts.unlink()
    refused = host.install()
    assert refused.returncode == 1 and "from before is back in place" in refused.stderr
    assert host.site_file.read_text() == before and host.site_link.is_symlink()
    assert not list(host.nginx.glob("sites-available/*.before"))


def test_a_site_file_put_there_by_hand_for_the_same_name_is_not_fought_over(host):
    by_hand = host.nginx / "sites-available" / "auth"
    by_hand.write_text("server {\n    server_name auth.example.org;\n}\n")
    (host.nginx / "sites-enabled" / "auth").symlink_to(by_hand)
    refused = host.install()
    assert refused.returncode == 1 and "already serves auth.example.org" in refused.stderr and "sites-enabled/auth" in refused.stderr
    assert not host.site_file.exists() and not host.calls.exists()


@pytest.mark.parametrize("snippet, said", [
    ("ssl-example.org.conf", "ARGONAUTH_NGINX_SSL_SNIPPET"),
    ("proxy.conf", "proxy_set_header X-Real-IP"),
])
def test_a_snippet_the_site_file_includes_must_be_there_first(host, snippet, said):
    (host.nginx / "snippets" / snippet).unlink()
    refused = host.install()
    assert refused.returncode == 1 and f"snippets/{snippet}, which is not there" in refused.stderr and said in refused.stderr
    assert not host.site_file.exists() and not host.calls.exists()


def test_show_says_what_would_be_installed_and_changes_nothing(host):
    shown = host.install("--show")
    assert shown.returncode == 0, shown.stderr
    assert f"=== {host.site_file}" in shown.stdout and f"=== {host.cron}" in shown.stdout and "deploy/backup.sh" in shown.stdout
    assert "would be made" in shown.stdout
    assert not host.site_file.exists() and not host.cron.exists() and not host.passphrase.exists() and not host.calls.exists()


def test_two_instances_on_one_machine_install_side_by_side(tmp_path):
    main, dev = Host(tmp_path, "argonauth", "auth.example.org"), Host(tmp_path, "argonauth_dev", "dev-auth.example.org")
    env = dev.root / "docker" / ".env"
    env.write_text(re.sub(r"(?m)^ARGONAUTH_PORT=\S*", "ARGONAUTH_PORT=1640", env.read_text()))
    assert main.install().returncode == 0 and dev.install().returncode == 0
    assert main.site_file != dev.site_file and main.cron != dev.cron
    assert "127.0.0.1:1640" in dev.site_file.read_text() and "zone=argonauth_dev_general" in dev.site_file.read_text()
    assert f"{dev.root}/deploy/backup.sh >> /var/log/argonauth_dev-cron.log" in dev.cron.read_text()
    assert main.passphrase.read_text() != dev.passphrase.read_text()
    # Neither will take the other's files
    clash = Host(tmp_path / "elsewhere", "argonauth", "auth.example.org")
    clash.nginx, clash.site_file, clash.site_link = main.nginx, main.site_file, main.site_link
    refused = clash.install()
    assert refused.returncode == 1 and "was not written for this checkout" in refused.stderr


# --- deploy/backup.sh with what install.sh set up ------------------------------------------------

def test_the_backup_is_encrypted_and_copied_with_the_key_from_the_env_file(host, tmp_path):
    assert host.install().returncode == 0
    host._tool("docker", 'case "$1" in exec) echo "CREATE TABLE t (i int);"; echo "-- Dump completed on 2026-12-11  3:30:00";; *) exit 1;; esac')
    seen = tmp_path / "s3cmd-calls"
    host._tool("s3cmd", f'echo "$@" >> "{seen}"\n[ "$1" != --config ] || cat "$2" > "{seen}.config"\ncase " $* " in *" info "*) echo "   ACL:       owner: FULL_CONTROL";; esac')
    env_file = host.root / "docker" / ".env"
    env_file.write_text(env_file.read_text() + (
        "\nARGONAUTH_BACKUP_S3_URI=s3://example-backups/argonauth\nARGONAUTH_BACKUP_S3_ENDPOINT=region.digitaloceanspaces.example\n"
        "ARGONAUTH_BACKUP_S3_ACCESS_KEY=DO00EXAMPLEKEY\nARGONAUTH_BACKUP_S3_SECRET_KEY=s3cr3t+key/value\n"))
    env = {"PATH": f"{host.bin}:{os.environ['PATH']}", "GNUPGHOME": str(tmp_path)}
    done = subprocess.run(["sh", str(host.root / "deploy" / "backup.sh")], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    dumps = list((host.root / "backups").glob("argonauth-*.sql.gz.gpg"))
    assert len(dumps) == 1 and b"CREATE TABLE" not in dumps[0].read_bytes()
    calls = seen.read_text()
    assert f"put {dumps[0]} s3://example-backups/argonauth/" in calls and "--acl-private" in calls
    # The storage key reaches s3cmd in a file, never on a command line, and the file does not outlive the run
    assert "s3cr3t" not in calls and "DO00EXAMPLEKEY" not in calls
    config = Path(f"{seen}.config").read_text()
    assert "access_key = DO00EXAMPLEKEY" in config and "secret_key = s3cr3t+key/value" in config
    assert "host_base = region.digitaloceanspaces.example" in config and "host_bucket = %(bucket)s.region.digitaloceanspaces.example" in config
    assert not list((host.root / "backups").glob(".s3cmd.*"))

    # And the dump can be read back with the passphrase install.sh made
    plain = subprocess.run(["sh", "-c", f'gpg --batch --quiet --pinentry-mode loopback --decrypt --passphrase-file "{host.passphrase}" "{dumps[0]}" | gzip -dc'],
                           env=env, capture_output=True, text=True)
    assert "CREATE TABLE t" in plain.stdout, plain.stderr


def test_a_storage_key_given_in_part_stops_the_backup_before_it_writes_anything(host):
    assert host.install().returncode == 0
    env_file = host.root / "docker" / ".env"
    env_file.write_text(env_file.read_text() + "\nARGONAUTH_BACKUP_S3_URI=s3://example-backups/argonauth\nARGONAUTH_BACKUP_S3_ACCESS_KEY=DO00EXAMPLEKEY\n")
    done = subprocess.run(["sh", str(host.root / "deploy" / "backup.sh")], env={"PATH": f"{host.bin}:{os.environ['PATH']}"}, capture_output=True, text=True)
    assert done.returncode == 1 and "go together" in done.stderr
    assert not (host.root / "backups").exists()


# --- What the app's container could do to the folder the passphrase is in ---------------------------

def test_a_link_where_the_passphrase_should_be_is_never_followed(host, tmp_path):
    target = tmp_path / "somebody-elses-file"
    target.write_text("precious\n")
    target.chmod(0o644)
    host.passphrase.parent.mkdir(parents=True)
    host.passphrase.symlink_to(target)
    refused = host.install()
    assert refused.returncode == 1 and "is a link, not a file" in refused.stderr
    assert target.read_text() == "precious\n" and target.stat().st_mode & 0o777 == 0o644
    done = subprocess.run(["sh", str(host.root / "deploy" / "backup.sh")], env={"PATH": f"{host.bin}:{os.environ['PATH']}"}, capture_output=True, text=True)
    assert done.returncode == 1 and "is a link" in done.stderr and not (host.root / "backups").exists()


def test_remove_takes_out_only_what_this_checkout_installed(host, tmp_path):
    assert host.install().returncode == 0
    other = Host(tmp_path / "elsewhere", "argonauth", "auth.example.org")
    other.nginx, other.site_file, other.site_link, other.cron, other.logrotate = host.nginx, host.site_file, host.site_link, host.cron, host.logrotate
    refused = other.install("--remove")
    if os.geteuid() == 0:
        assert refused.returncode == 1 and "was not written for this checkout; nothing removed" in refused.stderr
    else:
        assert refused.returncode == 1  # not root: refused before anything is looked at
    assert host.site_file.exists() and host.site_link.is_symlink() and host.cron.exists()
    if os.geteuid() == 0:
        removed = host.install("--remove")
        assert removed.returncode == 0, removed.stderr
        assert not host.site_file.exists() and not host.site_link.is_symlink() and not host.cron.exists()
        assert host.passphrase.exists()  # the dumps already made cannot be read without it
