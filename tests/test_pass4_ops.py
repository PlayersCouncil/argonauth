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
    assert "erase_account 22222222-2222-2222-2222-222222222222" in done.stdout and "11111111" not in done.stdout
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
