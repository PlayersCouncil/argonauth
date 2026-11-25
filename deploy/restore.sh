#!/bin/sh
# Restore a dump made by backup.sh into this checkout's running database container
# (<instance>_db: argonauth_db unless docker/.env names the instance otherwise).
#
#     sudo /srv/argonauth/deploy/restore.sh /srv/argonauth/backups/argonauth-2026-12-01T0330Z.sql.gz
#
# An encrypted dump (.sql.gz.gpg) is decrypted with ARGONAUTH_BACKUP_PASSPHRASE_FILE
# from docker/.env.
#
# The dump is decrypted and checked first, into a root-only file beside the backups: if
# it cannot be decrypted (a wrong passphrase), is not a whole gzip file, or does not look
# like a complete dump, the script says so and stops with nothing changed.
#
# Afterwards nobody is signed in: sessions, app tokens and rate-limit counters are not
# in a dump, and are emptied here in case the dump is an old one that has them. A
# session that was signed out, or belonged to a password since changed, must not come
# back to life with a restore.
#
# This REPLACES the database. Stop the app first (docker compose stop argonauth),
# restore, then start it again. To rehearse without touching the real database,
# see deploy/README.md, "Rehearsing a restore".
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

if docker ps --format '{{.Names}}' | grep -qx "$APP" && [ "$CONTAINER" = "$DB" ]; then
    echo "restore: the app container is running. Stop it first:  docker compose stop argonauth" >&2
    exit 1
fi
# When the dump was made, from its name (<instance>-2026-12-01T0330Z.sql.gz), as
# 2026-12-01T03:30 to compare with the erasure list's times. Empty if renamed.
DUMP_TIME=$(basename "$DUMP" | sed -n 's/^.*-\([0-9]\{4\}-[0-9][0-9]-[0-9][0-9]\)T\([0-9][0-9]\)\([0-9][0-9]\)Z\.sql\.gz\(\.gpg\)\{0,1\}$/\1T\2:\3/p')
ERASURES="$ROOT/docker/secrets/erasures.log"

# Decrypted and checked before anything is touched. Kept in a root-only folder, and removed
# however the script ends: it holds every password hash.
WORK=$(mkdir -p "$ROOT/backups" && chmod 700 "$ROOT/backups" && mktemp -d "$ROOT/backups/.restore.XXXXXX")
trap 'rm -rf -- "$WORK"' EXIT
trap 'exit 1' HUP INT TERM
PLAIN="$WORK/dump.sql.gz"
unchanged() { echo "restore: $1" >&2; echo "restore: nothing was changed." >&2; exit 1; }
case "$DUMP" in
*.gpg)
    PASSPHRASE_FILE=$(setting ARGONAUTH_BACKUP_PASSPHRASE_FILE)
    [ -s "$PASSPHRASE_FILE" ] || unchanged "$DUMP is encrypted and ARGONAUTH_BACKUP_PASSPHRASE_FILE is not set or not readable"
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

cat <<WARNING

    restore: this replaces the whole database in container $CONTAINER with
    restore:     $DUMP
    restore: made ${DUMP_TIME:-at a time its name does not show}.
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
    restore: be listed: tell people (deploy/README.md, "Restoring").

WARNING
printf 'Type restore to go ahead: '
read -r answer
[ "$answer" = restore ] || { echo "restore: not confirmed; nothing changed"; exit 1; }

DATABASE=$(setting MARIADB_DATABASE argonauth)
# From here the database changes. (The dump was checked above, so a failure now is the
# database's: it may then hold part of the dump, and the restore must be run again.)
if ! gzip -dc "$PLAIN" | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"'; then
    echo "restore: the database refused the dump part-way. It may now hold part of it: fix what" >&2
    echo "restore: the message above says and run this again. Do not start the app until then." >&2
    exit 1
fi
for table in $EMPTY_TABLES; do
    echo "DELETE FROM \`$DATABASE\`.\`$table\`;"
done | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"' \
    || { echo "restore: the dump is in, but emptying the session tables failed: run this again before starting the app" >&2; exit 1; }
echo "restore: done; nobody is signed in."

# The erasures made since the dump, to be made again before anyone can use those accounts
if [ -r "$ERASURES" ]; then
    # Only lines of the form the app writes (<time> <account ID>), each account once
    PATTERN='^[0-9]{4}-[0-9][0-9]-[0-9][0-9]T[0-9:]+Z [0-9a-fA-F-]+$'
    if [ -n "$DUMP_TIME" ]; then
        AGAIN=$(grep -E "$PATTERN" "$ERASURES" | awk -v since="$DUMP_TIME" 'substr($1, 1, 16) >= since { print $2 }' | sort -u)
    else
        echo "restore: the dump's name does not say when it was made, so every erasure on record is listed."
        AGAIN=$(grep -E "$PATTERN" "$ERASURES" | awk '{ print $2 }' | sort -u)
    fi
    if [ -n "$AGAIN" ]; then
        echo
        echo "restore: $(printf '%s\n' "$AGAIN" | wc -l | tr -d ' ') account(s) were erased after this dump was made and are back."
        echo "restore: Erase each again BEFORE starting the app, so that nobody can sign in to one"
        echo "restore: meanwhile (one at a time, in the foreground):"
        echo
        echo "    cd $ROOT/docker"
        for account in $AGAIN; do
            echo "    docker compose run --rm argonauth python manage.py erase_account $account --yes"
        done
        echo
        echo "restore: (An account that the dump already had erased, or that this dump does not have at all,"
        echo "restore: is refused by that command with a message saying so, and nothing changes: go on to the next.)"
    else
        echo "restore: no account was erased after this dump was made."
    fi
else
    echo "restore: $ERASURES is missing, so the erasures made since the dump cannot be listed."
    echo "restore: Check the admin's account log and the requests you answered (deploy/README.md, \"Restoring\")."
fi
# Second factors in the dump are sealed under the ARGONAUTH_MFA_KEY in force when it was made
echo
echo "restore: If ARGONAUTH_MFA_KEY has been changed since this dump was made, two-factor sign-in"
echo "restore: cannot read the restored rows. Before starting the app, put the key that was in force"
echo "restore: then into ARGONAUTH_MFA_KEY_OLD in docker/.env, run"
echo "restore:     cd $ROOT/docker && docker compose run --rm argonauth python manage.py reencrypt_second_factors"
echo "restore: (it must say 0 unreadable), and empty ARGONAUTH_MFA_KEY_OLD again (deploy/README.md, \"Restoring\")."
echo
echo "restore: Then start the app:  cd $ROOT/docker && docker compose up -d"
