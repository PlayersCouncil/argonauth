#!/bin/sh
# Nightly backup of Argonauth's database. Run by cron (install-cron.sh), or by hand:
#
#     sudo /srv/argonauth/deploy/backup.sh
#
# Writes a compressed dump to /srv/argonauth/backups, keeps the newest
# ARGONAUTH_BACKUP_KEEP (default 30), and, if ARGONAUTH_BACKUP_S3_URI is set in
# docker/.env, copies the new dump to that DO Space folder with s3cmd.
#
# The dump holds every account's email address and password hash. It is as
# sensitive as the database itself: the folder is root-only, and the Space
# folder must be private.
#
# NOT in the dump, and backed up once by hand instead (deploy/README.md):
#     docker/secrets/oidc_signing_key.pem     docker/.env
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENV_FILE="$ROOT/docker/.env"
BACKUPS="$ROOT/backups"
STAMP=$(date -u +%Y-%m-%dT%H%MZ)
OUT="$BACKUPS/argonauth-$STAMP.sql.gz"

setting() {  # setting NAME [default]: read one value from docker/.env without running it as shell
    value=$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed 's/[[:space:]]*#.*$//')
    printf '%s' "${value:-${2:-}}"
}

[ -r "$ENV_FILE" ] || { echo "backup: cannot read $ENV_FILE" >&2; exit 1; }
KEEP=$(setting ARGONAUTH_BACKUP_KEEP 30)
S3_URI=$(setting ARGONAUTH_BACKUP_S3_URI)
DATABASE=$(setting MARIADB_DATABASE argonauth)

mkdir -p "$BACKUPS"
chmod 700 "$BACKUPS"

# The root password is read inside the container from its own environment, so it
# never appears on a command line or in the process list of the host.
docker exec argonauth_db sh -c \
    'exec mariadb-dump --user=root --password="$MARIADB_ROOT_PASSWORD" --single-transaction --routines --databases "$1"' \
    sh "$DATABASE" | gzip -9 > "$OUT.partial"

# A dump that ends early is worse than none: mariadb-dump finishes with this line
if ! gzip -dc "$OUT.partial" | tail -n 1 | grep -q '^-- Dump completed'; then
    echo "backup: the dump did not complete; leaving $OUT.partial for inspection" >&2
    exit 1
fi
mv "$OUT.partial" "$OUT"
chmod 600 "$OUT"
echo "backup: wrote $OUT ($(du -h "$OUT" | cut -f1))"

# Keep the newest $KEEP
ls -1t "$BACKUPS"/argonauth-*.sql.gz | tail -n +"$((KEEP + 1))" | while read -r old; do
    rm -f -- "$old"
    echo "backup: removed $old"
done

if [ -n "$S3_URI" ]; then
    if ! command -v s3cmd >/dev/null 2>&1; then
        echo "backup: ARGONAUTH_BACKUP_S3_URI is set but s3cmd is not installed; the dump is local only" >&2
        exit 1
    fi
    s3cmd --quiet put "$OUT" "${S3_URI%/}/"
    echo "backup: copied to ${S3_URI%/}/"
    # The Space keeps the same number. Names sort by date, so the oldest come first.
    s3cmd ls "${S3_URI%/}/" | awk '{print $4}' | grep 'argonauth-.*\.sql\.gz$' | sort | head -n -"$KEEP" | while read -r old; do
        s3cmd --quiet del "$old"
        echo "backup: removed $old"
    done
else
    echo "backup: ARGONAUTH_BACKUP_S3_URI is not set; the dump is on this droplet only"
fi
