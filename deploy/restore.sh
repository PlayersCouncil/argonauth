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
printf 'Replace the database in container %s with %s? Type yes: ' "$CONTAINER" "$DUMP"
read -r answer
[ "$answer" = yes ] || { echo "restore: not confirmed; nothing changed"; exit 1; }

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
echo "restore: done; nobody is signed in. Start the app:  docker compose up -d"
