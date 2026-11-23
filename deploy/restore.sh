#!/bin/sh
# Restore a dump made by backup.sh into this checkout's running database container
# (<instance>_db: argonauth_db unless docker/.env names the instance otherwise).
#
#     sudo /srv/argonauth/deploy/restore.sh /srv/argonauth/backups/argonauth-2026-12-01T0330Z.sql.gz
#
# This REPLACES the database. Stop the app first (docker compose stop argonauth),
# restore, then start it again. To rehearse without touching the real database,
# see deploy/README.md, "Rehearsing a restore".
set -eu

DUMP=${1:?usage: restore.sh <dump.sql.gz>}
[ -r "$DUMP" ] || { echo "restore: cannot read $DUMP" >&2; exit 1; }
. "$(dirname "$0")/lib.sh"   # INSTANCE, APP, DB: this checkout's own containers
CONTAINER=${ARGONAUTH_DB_CONTAINER:-$DB}

if docker ps --format '{{.Names}}' | grep -qx "$APP" && [ "$CONTAINER" = "$DB" ]; then
    echo "restore: the app container is running. Stop it first:  docker compose stop argonauth" >&2
    exit 1
fi
printf 'Replace the database in container %s with %s? Type yes: ' "$CONTAINER" "$DUMP"
read -r answer
[ "$answer" = yes ] || { echo "restore: not confirmed; nothing changed"; exit 1; }

gzip -dc "$DUMP" | docker exec -i "$CONTAINER" sh -c 'exec mariadb --user=root --password="$MARIADB_ROOT_PASSWORD"'
echo "restore: done. Start the app:  docker compose up -d"
