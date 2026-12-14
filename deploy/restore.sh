#!/bin/sh
# Restore a dump made by backup.sh into this checkout's running database container
# (<instance>_db: argonauth_db unless docker/.env names the instance otherwise).
#
#     sudo /srv/argonauth/deploy/restore.sh /srv/argonauth/backups/argonauth-2026-12-01T0330Z.sql.gz
#
# An encrypted dump (.sql.gz.gpg) is decrypted with docker/secrets/backup-passphrase.
#
# The dump is decrypted and checked first, into a root-only file beside the backups: if
# it cannot be decrypted (a wrong passphrase), is not a whole gzip file, does not look
# like a complete dump, or is a dump of another database or another site (a dev
# instance's, whose database may have the same name), the script says so and stops with
# nothing changed.
#
# The database is dropped and made again from the dump, so that afterwards it holds exactly
# what the dump holds: a dump made before an upgrade leaves no table of the newer code
# behind, and `manage.py migrate` then brings it up to date as after any upgrade.
#
# Afterwards nobody is signed in: sessions, app tokens and rate-limit counters are not
# in a dump, and are emptied here in case the dump is an old one that has them. A
# session that was signed out, or belonged to a password since changed, must not come
# back to life with a restore.
#
# This REPLACES the database. Stop the site and its jobs first
# (docker compose stop argonauth argonauth_jobs), restore, then start them again. To rehearse without touching the real database,
# see docs/OPERATIONS.md, "Rehearsing A Restore".
#
# Everything done since the dump was made is undone, including what people were promised
# would stay done: an erased account is back, a changed password is the old one again, a
# removed second factor or connected login is back. The script says so and asks for the
# word "restore" before it starts. Afterwards it lists the erasures made since the dump,
# from docker/secrets/erasures.log (written by the app, outside the database), with the
# command that makes each one again.
set -eu

DUMP=${1:?usage: restore.sh <dump.sql.gz or dump.sql.gz.gpg>}
[ -r "$DUMP" ] || { echo "restore: cannot read $DUMP" >&2; exit 1; }
. "$(dirname "$0")/lib.sh"   # INSTANCE, APP, DB: this checkout's own containers
CONTAINER=${ARGONAUTH_DB_CONTAINER:-$DB}
[ "$CONTAINER" != "$DB" ] || refuse_if_instance_is_another_checkouts

# Neither the site nor its scheduled jobs may be using the database while it is replaced
if [ "$CONTAINER" = "$DB" ]; then
    for running in "$APP" "${APP}_jobs"; do
        if docker ps --format '{{.Names}}' | grep -qx "$running"; then
            echo "restore: the container $running is running. Stop the site and its jobs first:" >&2
            echo "restore:     cd $ROOT/docker && docker compose stop argonauth argonauth_jobs" >&2
            exit 1
        fi
    done
fi
ERASURES="$ROOT/docker/secrets/erasures.log"
DATABASE=$(setting MARIADB_DATABASE argonauth)
SITE_URL=$(setting ARGONAUTH_SITE_URL)
SITE_URL=${SITE_URL%/}

# Decrypted and checked before anything is touched. Kept in a root-only folder, and removed
# however the script ends: it holds every password hash.
WORK=$(mkdir -p "$ROOT/backups" && chmod 700 "$ROOT/backups" && mktemp -d "$ROOT/backups/.restore.XXXXXX")
trap 'rm -rf -- "$WORK"' EXIT
trap 'exit 1' HUP INT TERM
PLAIN="$WORK/dump.sql.gz"
unchanged() { echo "restore: $1" >&2; echo "restore: nothing was changed." >&2; exit 1; }
case "$DUMP" in
*.gpg)
    [ -s "$PASSPHRASE_FILE" ] || unchanged "$DUMP is encrypted and $PASSPHRASE_FILE, which it is decrypted with, is not there"
    gpg --batch --quiet --pinentry-mode loopback --decrypt --passphrase-file "$PASSPHRASE_FILE" --output "$PLAIN" "$DUMP" \
        || unchanged "$DUMP could not be decrypted with $PASSPHRASE_FILE (the wrong passphrase, or a damaged file)"
    ;;
*)
    cp -- "$DUMP" "$PLAIN" || unchanged "cannot copy $DUMP"
    ;;
esac
chmod 600 "$PLAIN"
gzip -t "$PLAIN" 2>/dev/null || unchanged "$DUMP is not a whole gzip file (cut short, or not a dump)"
# backup.sh writes nothing that mariadb-dump did not finish: its last line says so
gzip -dc "$PLAIN" | tail -n 1 | grep -q '^-- Dump completed' \
    || unchanged "$DUMP does not end as a complete database dump does (\"-- Dump completed\")"
gzip -dc "$PLAIN" | grep -q '^CREATE TABLE' \
    || unchanged "$DUMP has no tables in it"

# Which database the dump fills: backup.sh dumps one (--databases), which writes its
# CREATE DATABASE and USE lines. It must be this instance's, or the dump would load into
# another database while this one is dropped.
CREATES=$(gzip -dc "$PLAIN" | sed -n 's/^CREATE DATABASE [^`]*`\([^`]*\)`.*$/\1/p' | sort -u)
USES=$(gzip -dc "$PLAIN" | sed -n 's/^USE `\([^`]*\)`;$/\1/p' | sort -u)
[ -n "$CREATES$USES" ] \
    || unchanged "$DUMP does not say which database it fills (no CREATE DATABASE and USE lines: it was not made by backup.sh)"
[ "$CREATES" = "$DATABASE" ] && [ "$USES" = "$DATABASE" ] \
    || unchanged "$DUMP is a dump of the database '$(printf '%s' "$USES" | tr '\n' ' ')', not of this instance's '$DATABASE' (MARIADB_DATABASE in $ENV_FILE)"

# Which site the dump is of, and when it was made, from its first line (backup.sh writes
# "-- Argonauth backup: site=<ARGONAUTH_SITE_URL> instance=<name> made=<UTC time>"). The
# time is turned into 2026-12-01T03:30, to compare with the erasure list's times.
HEADER=$(gzip -dc "$PLAIN" | head -n 1)
case "$HEADER" in
"-- Argonauth backup: "*)
    DUMP_SITE=$(printf '%s\n' "$HEADER" | sed -n 's/^.* site=\([^ ]*\) .*$/\1/p')
    [ "$DUMP_SITE" = "$SITE_URL" ] \
        || unchanged "$DUMP is a backup of ${DUMP_SITE:-a site it does not name}, not of this site ($SITE_URL, ARGONAUTH_SITE_URL in $ENV_FILE)"
    DUMP_TIME=$(printf '%s\n' "$HEADER" | sed -n 's/^.* made=\([0-9]\{4\}-[0-9][0-9]-[0-9][0-9]\)T\([0-9][0-9]\)\([0-9][0-9]\)Z$/\1T\2:\3/p')
    UNNAMED_SITE=
    ;;
*)
    # Made by an older backup.sh, which did not write that line: only the file's name
    # (<instance>-2026-12-01T0330Z.sql.gz) says which instance it is of, and when
    case "$(basename "$DUMP")" in
        "$INSTANCE"-2*) ;;
        *) unchanged "$DUMP does not say which site it is of, and its name does not start with this instance's name ($INSTANCE-)" ;;
    esac
    DUMP_TIME=$(basename "$DUMP" | sed -n "s/^$INSTANCE-\([0-9]\{4\}-[0-9][0-9]-[0-9][0-9]\)T\([0-9][0-9]\)\([0-9][0-9]\)Z\.sql\.gz\(\.gpg\)\{0,1\}\$/\1T\2:\3/p")
    UNNAMED_SITE=yes
    ;;
esac

cat <<WARNING

    restore: this replaces the whole database in container $CONTAINER with
    restore:     $DUMP
    restore: made ${DUMP_TIME:-at a time its name does not show}.
WARNING
[ -z "$UNNAMED_SITE" ] || cat <<WARNING
    restore: It was made by an older backup.sh that did not record which site it is of:
    restore: be sure it is a dump of this site ($SITE_URL), not of another instance.
WARNING
cat <<WARNING
    restore:
    restore: Everything since then is undone, and nobody is told. In particular:
    restore:   - accounts erased since then are back, with their names and addresses
    restore:   - changed passwords are the old ones again (a password changed because
    restore:     it was stolen works again)
    restore:   - second factors and connected logins removed since then are back
    restore:   - accounts made since then, and their links to GEMP and other apps, are gone
    restore: Everybody is signed out.
    restore:
    restore: Afterwards this lists the erasures to make again. The other changes cannot
    restore: be listed: tell people (docs/OPERATIONS.md, "Restoring").

WARNING
printf 'Type restore to go ahead: '
read -r answer
[ "$answer" = restore ] || { echo "restore: not confirmed; nothing changed"; exit 1; }

# From here the database changes. It is dropped first and made again by the dump's own
# CREATE DATABASE line (with the dump's character set), so that no table the dump does not
# hold survives. Grants to the app's database user are kept by MariaDB across the drop.
# (The dump was checked above, so a failure now is the database's: it may then be empty
# or hold part of the dump, and the restore must be run again.)
if ! { printf 'DROP DATABASE IF EXISTS `%s`;\n' "$DATABASE"; gzip -dc "$PLAIN"; } \
        | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"'; then
    echo "restore: the database refused the dump part-way. It may now be empty or hold part of it:" >&2
    echo "restore: fix what the message above says and run this again. Do not start the app until then." >&2
    exit 1
fi
# Each table on its own: a dump made before an upgrade lacks the tables the upgrade added
# (MariaDB's error 1146), and there is then nothing in them to empty.
for table in $EMPTY_TABLES; do
    out=$(echo "DELETE FROM \`$DATABASE\`.\`$table\`;" \
          | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"' 2>&1) && continue
    case "$out" in
        *"ERROR 1146"*) ;;
        *) printf '%s\n' "$out" >&2
           echo "restore: the dump is in, but emptying $table failed: run this again before starting the app" >&2
           exit 1 ;;
    esac
done
echo "restore: done; nobody is signed in."

if [ "$CONTAINER" != "$DB" ]; then
    # A rehearsal (docs/OPERATIONS.md, "Rehearsing A Restore"): nothing below is for it
    echo "restore: this was into $CONTAINER, not this instance's database ($DB): the steps that"
    echo "restore: follow a real restore (migrations, erasures, the second-factor key) do not apply."
    exit 0
fi

# A dump older than the code lacks its newest migrations: they are applied as after an
# upgrade, before anything else uses the database. On a dump as new as the code it does nothing.
echo
echo "restore: Before starting the app, in order, one at a time, in the foreground:"
echo
echo "restore: 1. Bring the database up to this code's version:"
echo "    cd $ROOT/docker && docker compose run --rm argonauth python manage.py migrate"

# The erasures made since the dump, to be made again before anyone can use those accounts
if [ -r "$ERASURES" ]; then
    # Only lines of the form the app writes (<time> <account ID, a UUID>, and for a deletion
    # which admin made it and why after that), each account once.
    # Nothing shorter, and printed with --id (an ID only): erase_account also takes a username,
    # and a username can be all hex digits.
    PATTERN='^[0-9]{4}-[0-9][0-9]-[0-9][0-9]T[0-9:]+Z [0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}( .*)?$'
    if [ -n "$DUMP_TIME" ]; then
        AGAIN=$(grep -E "$PATTERN" "$ERASURES" | awk -v since="$DUMP_TIME" 'substr($1, 1, 16) >= since { print $2 }' | sort -u)
    else
        echo "restore: the dump's name does not say when it was made, so every erasure on record is listed."
        AGAIN=$(grep -E "$PATTERN" "$ERASURES" | awk '{ print $2 }' | sort -u)
    fi
    echo
    if [ -n "$AGAIN" ]; then
        echo "restore: 2. $(printf '%s\n' "$AGAIN" | wc -l | tr -d ' ') account(s) were erased after this dump was made and are back."
        echo "restore: Erase each again BEFORE starting the app, so that nobody can sign in to one"
        echo "restore: meanwhile (one at a time, in the foreground):"
        echo
        echo "    cd $ROOT/docker"
        for account in $AGAIN; do
            echo "    docker compose run --rm argonauth python manage.py erase_account --id $account --yes"
        done
        echo
        echo "restore: (An account that the dump already had erased, or that this dump does not have at all,"
        echo "restore: is refused by that command with a message saying so, and nothing changes: go on to the next.)"
    else
        echo "restore: 2. No account was erased after this dump was made."
    fi
else
    echo
    echo "restore: 2. $ERASURES is missing, so the erasures made since the dump cannot be listed."
    echo "restore: Check the admin's account log and the requests you answered (docs/OPERATIONS.md, \"Restoring\")."
fi
# Second factors in the dump are sealed under the ARGONAUTH_MFA_KEY in force when it was made
echo
echo "restore: 3. If ARGONAUTH_MFA_KEY has been changed since this dump was made, two-factor sign-in"
echo "restore: cannot read the restored rows. Before starting the app, put the key that was in force"
echo "restore: then into ARGONAUTH_MFA_KEY_OLD in docker/.env, run"
echo "restore:     cd $ROOT/docker && docker compose run --rm argonauth python manage.py reencrypt_second_factors"
echo "restore: (it must say 0 unreadable), and empty ARGONAUTH_MFA_KEY_OLD again (docs/OPERATIONS.md, \"Restoring\")."
echo
echo "restore: 4. Start the app:  cd $ROOT/docker && docker compose up -d"
echo
# The other sites (GEMP, RedBook) were told of the changes this restore has undone
echo "restore: 5. Once the app is up, tell the other sites how each account they know stands now:"
echo "restore:     docker exec $APP python manage.py send_notices --tell-again"
echo "restore: (docs/OPERATIONS.md, \"Restoring\": what they were told since the dump is otherwise kept there.)"
echo

