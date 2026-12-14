"""The fourth pass, operations: backup and restore (W-06), nginx's logs and limits (W-13, W-14),
and no default or example naming the Council's real sites (Decision 14, W-23)."""
import gzip
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")
needs_nginx = pytest.mark.skipif(shutil.which("nginx") is None, reason="needs nginx")


# --- W-06: a restore leaves exactly the dump -----------------------------------------------------

def _dump(database="argonauth", header=None, tables=("accounts_user",)):
    lines = [header] if header else []
    lines += ["-- MariaDB dump", f"CREATE DATABASE /*!32312 IF NOT EXISTS*/ `{database}`;", f"USE `{database}`;"]
    for table in tables:
        lines += [f"DROP TABLE IF EXISTS `{table}`;", f"CREATE TABLE `{table}` (id int);"]
    lines.append("-- Dump completed on 2026-12-01  3:30:01")
    return gzip.compress(("\n".join(lines) + "\n").encode())


@pytest.fixture
def droplet(tmp_path):
    """A checkout beside a docker/.env, with a stand-in for `docker`: every call and everything fed
    to `docker exec -i` is appended to a file; a fed statement naming MISSING_TABLE answers as
    MariaDB does for a table that does not exist, and one naming BROKEN_TABLE fails otherwise.
    `exec ... mariadb-dump` prints a small dump, as the database container would."""
    root = tmp_path / "argonauth"
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker" / "secrets").mkdir(parents=True)
    (root / "backups").mkdir()
    (root / "docker" / ".env").write_text("ARGONAUTH_SITE_URL=https://auth.example.org/\nMARIADB_DATABASE=argonauth\n")
    shims = tmp_path / "bin"
    shims.mkdir()
    calls = tmp_path / "calls"
    dump_text = gzip.decompress(_dump()).decode()
    (shims / "docker").write_text(f"""#!/bin/sh
echo "$@" >> {calls}
case "$1" in
  ps) exit 0 ;;
  inspect) exit 1 ;;
  exec)
    case "$*" in *mariadb-dump*) cat <<'DUMP'
{dump_text}DUMP
      exit 0 ;; esac
    fed=$(cat); printf '%s\\n' "$fed" >> {calls}
    case "$fed" in
      *MISSING_TABLE*) echo "ERROR 1146 (42S02) at line 1: Table 'argonauth.MISSING_TABLE' doesn't exist" >&2; exit 1 ;;
      *BROKEN_TABLE*) echo "ERROR 2013 (HY000): Lost connection to server during query" >&2; exit 1 ;;
    esac
    exit 0 ;;
esac
exit 1
""")
    (shims / "docker").chmod(0o755)
    env = {**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"}

    def restore(dump, name="argonauth-2026-12-01T0330Z.sql.gz", extra_env=None):
        path = root / "backups" / name
        path.write_bytes(dump)
        calls.unlink(missing_ok=True)
        done = subprocess.run(["sh", str(root / "deploy" / "restore.sh"), str(path)], input="restore\n",
                              capture_output=True, text=True, env={**env, **(extra_env or {})})
        return done, calls.read_text() if calls.exists() else ""

    return root, env, calls, restore


@needs_sh
def test_the_database_is_dropped_before_the_dump_is_loaded_so_no_newer_table_survives(droplet):
    """W-06: the dump is fed after a DROP DATABASE of this instance's database, so that the tables an
    upgrade added since the dump are gone and `migrate` can make them again."""
    *_, restore = droplet
    done, fed = restore(_dump())
    assert done.returncode == 0, done.stderr
    drop = fed.index("DROP DATABASE IF EXISTS `argonauth`;")
    assert drop < fed.index("CREATE DATABASE /*!32312 IF NOT EXISTS*/ `argonauth`;") < fed.index("CREATE TABLE `accounts_user`")
    # and the operator is told to run the migrations before anything else
    assert "manage.py migrate" in done.stdout
    assert done.stdout.index("manage.py migrate") < done.stdout.index("docker compose up -d")


@needs_sh
@pytest.mark.parametrize("dump, name, why", [
    (_dump(database="argonauth_dev"), "argonauth-2026-12-01T0330Z.sql.gz", "another database"),
    (_dump(header="-- Argonauth backup: site=https://dev-auth.example.org instance=argonauth made=2026-12-01T0330Z"),
     "argonauth-2026-12-01T0330Z.sql.gz", "another site whose database has the same name"),
    (_dump(), "argonauth_dev-2026-12-01T0330Z.sql.gz", "an older dump, named after another instance"),
    (_dump(), "copy.sql.gz", "an older dump whose name says nothing"),
    (gzip.compress(b"CREATE TABLE `t` (i int);\n-- Dump completed\n"), "argonauth-2026-12-01T0330Z.sql.gz",
     "no database named: it would fail after the drop"),
], ids=["another-database", "another-site", "older-other-instance", "older-unnamed", "no-database"])
def test_a_dump_of_another_database_or_site_is_refused_before_anything_is_touched(droplet, dump, name, why):
    """W-06, N4-K5-04: refused with nothing sent to the database, an error, and no "done"."""
    *_, restore = droplet
    done, fed = restore(dump, name=name)
    assert done.returncode != 0 and "nothing was changed" in done.stderr and "restore: done" not in done.stdout, why
    assert "exec" not in fed, why


@needs_sh
def test_a_dump_of_this_site_is_restored_whatever_its_file_is_called_and_its_time_is_read_from_inside(droplet):
    """The first line backup.sh writes names the site and the time: a renamed file is still known."""
    root, _, _, restore = droplet
    (root / "docker" / "secrets" / "erasures.log").write_text(
        "2026-11-30T10:00:00Z 11111111-1111-1111-1111-111111111111\n2026-12-02T10:00:00Z 22222222-2222-2222-2222-222222222222\n")
    header = "-- Argonauth backup: site=https://auth.example.org instance=argonauth made=2026-12-01T0330Z"
    done, fed = restore(_dump(header=header), name="renamed.sql.gz")
    assert done.returncode == 0, done.stderr
    assert "erase_account --id 22222222-2222-2222-2222-222222222222 --yes" in done.stdout and "11111111" not in done.stdout
    assert "older backup.sh" not in done.stdout


@needs_sh
def test_an_older_dump_with_no_site_line_is_restored_with_a_warning(droplet):
    *_, restore = droplet
    done, _ = restore(_dump())
    assert done.returncode == 0, done.stderr
    assert "did not record which site it is of" in done.stdout


@needs_sh
def test_backup_writes_the_site_line_that_restore_reads(droplet):
    root, env, calls, restore = droplet
    made = subprocess.run(["sh", str(root / "deploy" / "backup.sh")], capture_output=True, text=True, env=env)
    assert made.returncode == 0, made.stderr
    [written] = list((root / "backups").glob("argonauth-2*.sql.gz"))
    first = gzip.decompress(written.read_bytes()).decode().splitlines()[0]
    assert first.startswith("-- Argonauth backup: site=https://auth.example.org instance=argonauth made=2")
    done, fed = restore(written.read_bytes(), name="anything.sql.gz")
    assert done.returncode == 0 and "older backup.sh" not in done.stdout, done.stderr
    # The same file in a checkout of another site is refused
    (root / "docker" / ".env").write_text("ARGONAUTH_SITE_URL=https://dev-auth.example.org\nMARIADB_DATABASE=argonauth\n")
    done, fed = restore(written.read_bytes(), name=written.name)
    assert done.returncode != 0 and "is a backup of https://auth.example.org" in done.stderr and "exec" not in fed


@needs_sh
def test_a_table_the_older_dump_lacks_is_not_an_error_when_the_sessions_are_emptied(droplet):
    """After the drop, a dump from before an upgrade has no table for what the upgrade added: there is
    nothing in it to empty (MariaDB's 1146). Any other failure still stops the restore."""
    root, *_, restore = droplet
    lib = root / "deploy" / "lib.sh"
    original = lib.read_text()
    lib.write_text(original.replace('EMPTY_TABLES="django_session', 'EMPTY_TABLES="MISSING_TABLE django_session'))
    done, fed = restore(_dump())
    assert done.returncode == 0 and "restore: done" in done.stdout, done.stderr
    assert "DELETE FROM `argonauth`.`django_session`;" in fed  # the tables after it are still emptied
    lib.write_text(original.replace('EMPTY_TABLES="django_session', 'EMPTY_TABLES="BROKEN_TABLE django_session'))
    done, fed = restore(_dump())
    assert done.returncode != 0 and "restore: done" not in done.stdout and "emptying BROKEN_TABLE failed" in done.stderr


@needs_sh
def test_a_rehearsal_into_a_scratch_container_does_not_print_the_live_steps(droplet):
    """K5 (Info): the erasure commands and the second-factor steps are for the real database only."""
    root, *_, restore = droplet
    (root / "docker" / "secrets" / "erasures.log").write_text("2026-12-02T10:00:00Z 22222222-2222-2222-2222-222222222222\n")
    done, fed = restore(_dump(), extra_env={"ARGONAUTH_DB_CONTAINER": "argonauth_restore_test"})
    assert done.returncode == 0, done.stderr
    assert "exec -i argonauth_restore_test" in fed
    assert "erase_account" not in done.stdout and "reencrypt_second_factors" not in done.stdout


# --- W-13, W-14: nginx, run for real --------------------------------------------------------------

def _render(root, snippet="snippets/ssl-test.conf"):
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker").mkdir()
    (root / "docker" / ".env").write_text("ARGONAUTH_PORT=1630\nARGONAUTH_SITE_URL=https://auth.example.org\n"
                                          + (f"ARGONAUTH_NGINX_SSL_SNIPPET={snippet}\n" if snippet is not None else ""))
    return subprocess.run(["sh", str(root / "deploy" / "nginx-conf.sh")], capture_output=True, text=True)


@needs_sh
def test_the_nginx_file_names_the_certificate_snippet_from_docker_env_and_has_no_default(tmp_path):
    """Decision 14: the snippet is this droplet's own; a checkout that does not name one gets a
    message saying what to set, not a site file that includes somebody else's."""
    made = _render(tmp_path / "a")
    assert made.returncode == 0 and "include snippets/ssl-test.conf;" in made.stdout, made.stderr
    missing = _render(tmp_path / "b", snippet=None)
    assert missing.returncode == 1 and missing.stdout == "" and "ARGONAUTH_NGINX_SSL_SNIPPET" in missing.stderr
    odd = _render(tmp_path / "c", snippet="x.conf; include /etc/passwd")
    assert odd.returncode == 1 and odd.stdout == ""


class _Nginx:
    """The rendered site file in a real nginx (plain listener in place of the certificate snippet),
    with BOTH its log files moved into the test's folder, so that what the site file sends to the
    error log is seen whichever level it sets. The http-level error log is at nginx's default
    level, as on the droplet."""

    def __init__(self, tmp_path, upstream):
        import socket

        def free():
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                return probe.getsockname()[1]

        self.port = free()
        self.dir = tmp_path
        made = _render(tmp_path / "argonauth")
        assert made.returncode == 0, made.stderr
        self.access, self.error = tmp_path / "access.log", tmp_path / "error.log"
        site = (made.stdout.replace("127.0.0.1:1630", f"127.0.0.1:{upstream}")
                .replace("/var/log/nginx/access.log", str(self.access)).replace("/var/log/nginx/error.log", str(self.error)))
        (tmp_path / "snippets").mkdir()
        (tmp_path / "snippets" / "ssl-test.conf").write_text(f"listen 127.0.0.1:{self.port};\n")
        (tmp_path / "snippets" / "proxy.conf").write_text("proxy_http_version 1.1;\nproxy_set_header Host $host;\n")
        (tmp_path / "site.conf").write_text(site)
        temp = " ".join(f"{kind}_temp_path {tmp_path}/t;" for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
        (tmp_path / "nginx.conf").write_text(
            f"pid {tmp_path}/nginx.pid; error_log {self.error}; worker_processes 1;\nevents {{ worker_connections 64; }}\n"
            f"http {{ access_log {self.access}; {temp}\n  map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}\n"
            f"  include {tmp_path}/site.conf; }}\n")
        self.cmd = ["nginx", "-p", str(tmp_path), "-e", str(self.error), "-c", str(tmp_path / "nginx.conf")]

    def __enter__(self):
        subprocess.run([*self.cmd, "-t"], check=True, capture_output=True)
        subprocess.run(self.cmd, check=True, capture_output=True)
        return self

    def __exit__(self, *exc):
        subprocess.run([*self.cmd, "-s", "stop"], capture_output=True)

    def send(self, raw):
        import socket

        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as conn:
            conn.sendall(raw.encode("latin-1"))
            answer = b""
            while chunk := conn.recv(65536):
                answer += chunk
        return int(answer.split(b" ", 2)[1])

    def get(self, target, headers="", method="GET"):
        body = "Content-Length: 0\r\n" if method == "POST" else ""
        return self.send(f"{method} {target} HTTP/1.1\r\nHost: auth.example.org\r\n{headers}{body}Connection: close\r\n\r\n")

    def logs(self):
        import time

        time.sleep(0.3)
        return tuple(p.read_text(errors="replace") if p.exists() else "" for p in (self.access, self.error))


@pytest.fixture
def app_upstream():
    import http.server
    import threading

    class App(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        do_POST = do_GET

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


SECRETS = ["/accounts/password/reset/key/1-SEKRIT0123/", "/accounts/confirm-email/MQ:SEKRIT:key/",
           "/accounts/login/?next=%2Faccounts%2Fconfirm-email%2FSEKRIT%2F", "/accounts/login/?next=/accounts/confirm-email/SEKRIT/",
           "/identity/o/logout?id_token_hint=SEKRIT.token"]


def _dead_port():
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@needs_sh
@needs_nginx
def test_with_the_app_down_no_secret_link_reaches_the_error_log_and_a_post_still_reaches_the_app(tmp_path, app_upstream):
    """W-13: a restart (nothing upstream) writes "connect() failed ... request: <the line>" at error level.
    Every way a secret rides in a request line: the reset and confirmation links, a link in `next=`, the
    sign-out address with its ID token. A POST carrying a link in its query keeps its method to the app."""
    with _Nginx(tmp_path / "down", upstream=_dead_port()) as nginx:
        for target in SECRETS:
            assert nginx.get(target) == 502
        assert nginx.get("/privacy/") == 502  # an ordinary page still has its error line
        access, error = nginx.logs()
    assert "SEKRIT" not in access + error, error
    assert "connect() failed" in error and '"GET /privacy/ HTTP/1.1"' in error
    assert access.count("(a secret link)") == 4 and "/identity/o/logout (query not logged)" in access
    with _Nginx(tmp_path / "up", upstream=app_upstream) as nginx:
        assert nginx.get("/accounts/login/?next=/accounts/confirm-email/SEKRIT/", method="POST") == 200


@needs_sh
@needs_nginx
def test_a_secret_link_refused_by_a_limit_is_not_in_the_error_log(tmp_path, app_upstream):
    with _Nginx(tmp_path, upstream=app_upstream) as nginx:
        statuses = [nginx.get(target) for _ in range(5) for target in SECRETS[:4]]
        assert 429 in statuses
        access, error = nginx.logs()
    assert "SEKRIT" not in access + error, error


@needs_sh
@needs_nginx
def test_a_request_nginx_refuses_before_choosing_a_location_is_logged_without_its_secret(tmp_path, app_upstream):
    """K5: a request line too long, a header too big (a cookie over 8 KB), a bad header line: nginx
    answers 414 or 400 from the server's own log line, which used to hold the request line."""
    with _Nginx(tmp_path, upstream=app_upstream) as nginx:
        assert nginx.get(SECRETS[0] + "a" * 9000) == 414
        assert nginx.get(SECRETS[1], headers="Cookie: " + "c" * 9000 + "\r\n") == 400
        assert nginx.get(SECRETS[0], headers="Bad Header\x01: y\r\n") == 400
        access, error = nginx.logs()
    assert "SEKRIT" not in access + error, access
    # Whatever the address: nginx never read it properly, so no pattern is trusted with it (Y-12)
    assert access.count("(refused before it was read)") == 3


@needs_sh
@needs_nginx
def test_a_secret_referer_is_not_logged_and_browsers_are_told_to_send_only_the_sites_name(tmp_path, app_upstream):
    """W-13, N4-K5-02."""
    with _Nginx(tmp_path, upstream=app_upstream) as nginx:
        raw = (f"GET /privacy/ HTTP/1.1\r\nHost: auth.example.org\r\nReferer: https://auth.example.org{SECRETS[1]}\r\n"
               "Connection: close\r\n\r\n")
        import socket

        with socket.create_connection(("127.0.0.1", nginx.port), timeout=10) as conn:
            conn.sendall(raw.encode())
            answer = b""
            while chunk := conn.recv(65536):
                answer += chunk
        nginx.get("/privacy/", headers="Referer: https://gemp.example.org/\r\n")
        access, _ = nginx.logs()
    assert b"\r\nReferrer-Policy: strict-origin\r\n" in answer
    assert "SEKRIT" not in access and '"(a secret link)"' in access and '"https://gemp.example.org/"' in access


@needs_sh
@needs_nginx
def test_waiting_browsers_polling_never_shut_their_address_out_of_signing_in(tmp_path, app_upstream):
    """W-14: ten browsers behind one address, each asking every two seconds, as a quick burst of a
    minute's worth from each of three: none refused, and the address still signs in."""
    with _Nginx(tmp_path, upstream=app_upstream) as nginx:
        polls = [nginx.get("/accounts/confirm-email/status/") for _ in range(30)]
        assert polls.count(200) == 30, polls
        for _ in range(15):
            assert nginx.get("/accounts/login/") == 200
        access, _ = nginx.logs()
    assert '"GET /accounts/confirm-email/status/ HTTP/1.1" 200' in access  # its own ordinary line


@pytest.mark.django_db
def test_the_app_sends_only_its_name_as_the_referer(client):
    assert client.get("/accounts/login/")["Referrer-Policy"] == "strict-origin"


# --- Decision 14 (W-23): no default names a real site ---------------------------------------------

def _load(env, show):
    import sys

    full = {"PATH": os.environ["PATH"], "DJANGO_SETTINGS_MODULE": "argonauth.settings", **env}
    code = f"import django; from django.conf import settings as s; django.setup(); print({show})"
    return subprocess.run([sys.executable, "-c", code], cwd=REPO / "app", env=full, capture_output=True, text=True)


SERVER = {"ARGONAUTH_SITE_URL": "https://auth.example.org", "ARGONAUTH_SECRET_KEY": "x" * 64, "ARGONAUTH_MFA_KEY": "m" * 64,
          "ARGONAUTH_DB_PASSWORD": "pw", "ARGONAUTH_EMAIL_URL": "smtp://smtp.example.org",
          "ARGONAUTH_EMAIL_FROM": "Accounts <accounts@example.org>", "ARGONAUTH_CONTACT_EMAIL": "help@example.org"}
LOCAL = {"ARGONAUTH_LOCAL": "1", "ARGONAUTH_SITE_URL": "http://localhost:1630", "ARGONAUTH_SECRET_KEY": "x",
         "ARGONAUTH_DB_ENGINE": "sqlite", "ARGONAUTH_EMAIL_URL": "smtp://mailpit:1025"}


@pytest.mark.parametrize("name", ["ARGONAUTH_EMAIL_FROM", "ARGONAUTH_CONTACT_EMAIL"])
def test_a_server_refuses_to_start_without_a_from_line_or_a_contact_address(name):
    refused = _load({k: v for k, v in SERVER.items() if k != name}, "1")
    assert refused.returncode != 0 and f"{name} must be set on a server" in refused.stderr
    assert _load({**SERVER, name: "   "}, "1").returncode != 0  # blank is not a value


def test_a_server_uses_the_from_line_and_contact_address_it_is_given():
    out = _load(SERVER, "(s.DEFAULT_FROM_EMAIL, s.SERVER_EMAIL, s.CONTACT_EMAIL)")
    assert out.stdout.strip() == str(("Accounts <accounts@example.org>",) * 2 + ("help@example.org",)), out.stderr


@pytest.mark.parametrize("bad", ["Accounts <help@example.org>", "a@b@c", "help@example.org, other@example.org", 'x"@example.org'])
def test_the_contact_address_is_one_plain_address(bad):
    """It is written into mailto: links and sentences."""
    assert _load({**SERVER, "ARGONAUTH_CONTACT_EMAIL": bad}, "1").returncode != 0


def test_a_dev_machine_needs_neither_and_offers_only_the_sites_it_is_given():
    out = _load(LOCAL, "(s.DEFAULT_FROM_EMAIL, s.CONTACT_EMAIL, s.APP_LINKS, s.REDBOOK_URL)")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == str(("Player's Council Accounts <accounts@localhost>", "accounts@localhost", [], ""))
    out = _load({**LOCAL, "ARGONAUTH_APP_URL_GEMP": "http://localhost:17001/gemp-lotr/", "ARGONAUTH_APP_URL_WIKI": "",
                 "ARGONAUTH_APP_URL_FORUM": "off"}, "[(a['key'], a['url']) for a in s.APP_LINKS]")
    assert out.stdout.strip() == str([("gemp", "http://localhost:17001/gemp-lotr/")]), out.stderr


def test_the_local_example_works_as_copied_and_offers_the_local_sites():
    """The values docker/.env.local.example sets, as compose passes them to the app."""
    import re

    example = (REPO / "docker" / ".env.local.example").read_text()
    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    values = {}
    for line in example.splitlines():
        found = re.match(r"(ARGONAUTH_[A-Z_]+)=(\S*)", line)
        if found and f"{found.group(1)}: ${{{found.group(1)}:-}}" in compose:
            values[found.group(1)] = found.group(2)
    env = {**values, "ARGONAUTH_DB_ENGINE": "sqlite", "ARGONAUTH_EMAIL_URL": "smtp://mailpit:1025"}
    out = _load(env, "([(a['label'], a['url']) for a in s.APP_LINKS], s.REDBOOK_URL, s.CONTACT_EMAIL)")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == str(([("GEMP", "http://localhost:17001/gemp-lotr/"), ("RedBook", "http://localhost:1300/"),
                                       ("Reference Client", "http://localhost:1632/login")], "http://localhost:1300/",
                                      "accounts@localhost"))


def test_every_setting_the_examples_name_for_the_app_is_passed_by_compose():
    import re

    compose = (REPO / "docker" / "docker-compose.yml").read_text()
    for name in ("ARGONAUTH_CONTACT_EMAIL", "ARGONAUTH_REDBOOK_URL", "ARGONAUTH_EMAIL_FROM"):
        assert f"{name}: ${{{name}:-}}" in compose, name
        for example in (".env.local.example", ".env.prod.example"):
            assert re.search(rf"(?m)^#?{name}=", (REPO / "docker" / example).read_text()), (example, name)


def test_the_production_example_holds_placeholders_only():
    import re

    text = (REPO / "docker" / ".env.prod.example").read_text()
    hosts = set(re.findall(r"https?://([\w.-]+)", text)) | set(re.findall(r"@([\w-]+\.[\w.-]+)", text))
    assert hosts and all(h == "example.org" or h.endswith(".example.org") for h in hosts), hosts


@pytest.mark.django_db
def test_with_no_redbook_address_the_claim_sentence_is_not_shown(settings):
    from .helpers import make_user
    from .test_hardening import signed_in

    browser = signed_in(make_user())
    settings.REDBOOK_URL = ""
    assert "Claim your historical accounts" not in browser.get("/linked/").content.decode()
    settings.REDBOOK_URL = "https://redbook.example.org/"
    assert 'Claim your historical accounts <a href="https://redbook.example.org/">on RedBook</a>.' in \
        browser.get("/linked/").content.decode()


@pytest.mark.django_db
def test_with_no_site_addresses_the_where_to_next_row_is_not_shown(settings, client):
    from .helpers import PASSWORD, make_user

    settings.APP_LINKS = []
    make_user()
    body = client.post("/accounts/login/", {"login": "frodo", "password": PASSWORD}, follow=True).content.decode()
    assert "<h1>Profile</h1>" in body and "where-next" not in body


@needs_sh
def test_a_line_in_the_erasure_list_that_is_not_an_account_id_is_never_offered_for_erasure(droplet):
    """K3 (Info): erase_account takes a username too, and a username may be all hex digits: a tampered
    line naming one must not be printed as a command that would erase that live account."""
    root, *_, restore = droplet
    (root / "docker" / "secrets" / "erasures.log").write_text(
        "2026-12-02T10:00:00Z deadbeef\n2026-12-02T10:00:00Z 22222222-2222-2222-2222-222222222222\n")
    done, _ = restore(_dump())
    assert "erase_account --id 22222222-2222-2222-2222-222222222222 --yes" in done.stdout and "deadbeef" not in done.stdout
