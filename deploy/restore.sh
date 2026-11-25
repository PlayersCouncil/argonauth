#!/bin/sh
# Restore a dump made by backup.sh into this checkout's running database container
# (<instance>_db: argonauth_db unless docker/.env names the instance otherwise).
#
#     sudo /srv/argonauth/deploy/restore.sh /srv/argonauth/backups/argonauth-2026-12-01T0330Z.sql.gz
#
# An encrypted dump (.sql.gz.gpg) is decrypted with ARGONAUTH_BACKUP_PASSPHRASE_FILE
# from docker/.env.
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

case "$DUMP" in
*.gpg)
    PASSPHRASE_FILE=$(setting ARGONAUTH_BACKUP_PASSPHRASE_FILE)
    [ -s "$PASSPHRASE_FILE" ] || { echo "restore: $DUMP is encrypted and ARGONAUTH_BACKUP_PASSPHRASE_FILE is not set or not readable" >&2; exit 1; }
    reader() { gpg --batch --quiet --pinentry-mode loopback --decrypt --passphrase-file "$PASSPHRASE_FILE" "$DUMP" | gzip -dc; } ;;
*)
    reader() { gzip -dc "$DUMP"; } ;;
esac
DATABASE=$(setting MARIADB_DATABASE argonauth)
reader | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"'
for table in $EMPTY_TABLES; do
    echo "DELETE FROM \`$DATABASE\`.\`$table\`;"
done | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"'
echo "restore: done; nobody is signed in."

# The erasures made since the dump, to be made again before anyone can use those accounts
if [ -r "$ERASURES" ]; then
    if [ -n "$DUMP_TIME" ]; then
        AGAIN=$(awk -v since="$DUMP_TIME" 'substr($1, 1, 16) >= since { print $2 }' "$ERASURES" | sort -u)
    else
        echo "restore: the dump's name does not say when it was made, so every erasure on record is listed."
        AGAIN=$(awk '{ print $2 }' "$ERASURES" | sort -u)
    fi
    if [ -n "$AGAIN" ]; then
        echo
        echo "restore: $(printf '%s\n' "$AGAIN" | wc -l | tr -d ' ') account(s) were erased after this dump was made and are back."
        echo "restore: Start the app, then erase each again (one at a time, in the foreground):"
        echo
        for account in $AGAIN; do
            echo "    docker exec $APP python manage.py erase_account $account --yes"
        done
        echo
        echo "restore: (An account that the dump already had erased says so, and nothing changes.)"
    else
        echo "restore: no account was erased after this dump was made."
    fi
else
    echo "restore: $ERASURES is missing, so the erasures made since the dump cannot be listed."
    echo "restore: Check the admin's account log and the requests you answered (deploy/README.md, \"Restoring\")."
fi
echo
echo "restore: Start the app:  docker compose up -d"
