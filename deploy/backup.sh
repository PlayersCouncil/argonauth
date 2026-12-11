#!/bin/sh
# Nightly backup of Argonauth's database. Run by cron (installed by install.sh), or by hand:
#
#     sudo /srv/argonauth/deploy/backup.sh
#
# Writes a compressed dump to the backups folder of this checkout, named
# <instance>-<UTC time>.sql.gz.gpg, keeps the newest ARGONAUTH_BACKUP_KEEP (default 30),
# and, if ARGONAUTH_BACKUP_S3_URI is set in docker/.env, copies the new dump to that
# folder of S3-compatible storage (a DigitalOcean Space, say) with s3cmd.
#
# The dump holds every account's email address and password hash. It is as
# sensitive as the database itself: the folder is root-only.
#
# Encryption. Dumps are encrypted with gpg as they are written, with the one long line in
# docker/secrets/backup-passphrase (made by install.sh, readable by root only). Without
# that file a dump is written plain (<...>.sql.gz) and never leaves this machine: storage
# keeps an object private by one setting on that object, and nothing else would stand
# between a dump and the world.
#
# Left out of the dump (their tables are restored empty): signed-in sessions, app
# tokens, rate-limit counters and the cache. A dump is therefore not a set of live
# sessions, and restoring one does not bring back sessions that were signed out.
#
# NOT in the dump, and copied off the machine by hand instead (docs/OPERATIONS.md):
#     docker/secrets/     docker/.env
set -eu

. "$(dirname "$0")/lib.sh"   # ROOT, ENV_FILE, setting, INSTANCE, DB, PASSPHRASE_FILE
BACKUPS="$ROOT/backups"
STAMP=$(date -u +%Y-%m-%dT%H%MZ)
# Named after the instance, so two instances may share one Space folder without
# either one pruning the other's dumps
OUT="$BACKUPS/$INSTANCE-$STAMP.sql.gz"

KEEP=$(setting ARGONAUTH_BACKUP_KEEP 30)
S3_URI=$(setting ARGONAUTH_BACKUP_S3_URI)
S3_ENDPOINT=$(setting ARGONAUTH_BACKUP_S3_ENDPOINT)
S3_ACCESS_KEY=$(setting ARGONAUTH_BACKUP_S3_ACCESS_KEY)
S3_SECRET_KEY=$(setting ARGONAUTH_BACKUP_S3_SECRET_KEY)
DATABASE=$(setting MARIADB_DATABASE argonauth)
SITE_URL=$(setting ARGONAUTH_SITE_URL)

# Checked before anything is written or deleted. Compared as a number, not as text:
# "00" is zero, and zero would delete every dump, the new one included.
case "$KEEP" in
    ''|*[!0-9]*) KEEP_NUMBER= ;;
    *) KEEP_NUMBER=$(printf '%s' "$KEEP" | sed 's/^0*//') ;;
esac
if [ -z "$KEEP_NUMBER" ] || [ "$KEEP_NUMBER" -lt 1 ]; then
    echo "backup: ARGONAUTH_BACKUP_KEEP must be a whole number, 1 or more (it is '$KEEP'); nothing done" >&2
    exit 1
fi
KEEP=$KEEP_NUMBER
ENCRYPTED=
# The folder the passphrase is in belongs to the app's container. A file put there by
# anyone but the user running this is not the passphrase install.sh made.
if [ -L "$PASSPHRASE_FILE" ] || { [ -e "$PASSPHRASE_FILE" ] && ! [ -O "$PASSPHRASE_FILE" ]; }; then
    echo "backup: $PASSPHRASE_FILE is a link, or is not this user's own file. Something has replaced it; nothing done" >&2
    exit 1
fi
if [ -s "$PASSPHRASE_FILE" ]; then
    command -v gpg >/dev/null 2>&1 || { echo "backup: $PASSPHRASE_FILE is there but gpg is not installed; nothing done" >&2; exit 1; }
    ENCRYPTED=1
    OUT="$OUT.gpg"
elif [ -n "$S3_URI" ]; then
    echo "backup: ARGONAUTH_BACKUP_S3_URI is set and there is no $PASSPHRASE_FILE." >&2
    echo "backup: dumps leave this machine only encrypted. deploy/install.sh makes the passphrase; nothing done" >&2
    exit 1
fi
if [ -n "$S3_URI" ] && [ -n "$S3_ENDPOINT$S3_ACCESS_KEY$S3_SECRET_KEY" ]; then
    if [ -z "$S3_ENDPOINT" ] || [ -z "$S3_ACCESS_KEY" ] || [ -z "$S3_SECRET_KEY" ]; then
        echo "backup: ARGONAUTH_BACKUP_S3_ENDPOINT, _ACCESS_KEY and _SECRET_KEY in $ENV_FILE go together: all three, or none" >&2
        echo "backup: (with none, s3cmd's own configuration on this machine is used); nothing done" >&2
        exit 1
    fi
fi

mkdir -p "$BACKUPS"
chmod 700 "$BACKUPS"

# The root password is read inside the container from its own environment, so it
# never appears on a command line or in the process list of the host.
# The tables in EMPTY_TABLES (lib.sh) are dumped as empty tables.
# The first line says which site and instance the dump is of, and when it was made:
# restore.sh refuses a dump of another site (a dev instance's, say, whose database has the
# same name) and reads the time from here even if the file is renamed.
PLAIN="$BACKUPS/.$INSTANCE-$STAMP.sql.gz.partial"
{
    printf -- '-- Argonauth backup: site=%s instance=%s made=%s\n' "${SITE_URL%/}" "$INSTANCE" "$STAMP"
    docker exec "$DB" sh -c \
        'db=$1; shift; skip=; for t in "$@"; do skip="$skip --ignore-table-data=$db.$t"; done
         exec mariadb-dump --user=root --password="$MARIADB_ROOT_PASSWORD" --single-transaction --routines $skip --databases "$db"' \
        sh "$DATABASE" $EMPTY_TABLES
} | gzip -9 > "$PLAIN"
chmod 600 "$PLAIN"

# A dump that ends early is worse than none: mariadb-dump finishes with this line
if ! gzip -dc "$PLAIN" | tail -n 1 | grep -q '^-- Dump completed'; then
    echo "backup: the dump did not complete; leaving $PLAIN for inspection" >&2
    exit 1
fi
if [ -n "$ENCRYPTED" ]; then
    gpg --batch --yes --quiet --pinentry-mode loopback --symmetric --cipher-algo AES256 --passphrase-file "$PASSPHRASE_FILE" --output "$OUT" "$PLAIN"
    rm -f -- "$PLAIN"
else
    mv "$PLAIN" "$OUT"
fi
chmod 600 "$OUT"
echo "backup: wrote $OUT ($(du -h "$OUT" | cut -f1))"

# Keep the newest $KEEP
ls -1t "$BACKUPS/$INSTANCE"-2*.sql.gz* | tail -n +"$((KEEP + 1))" | while read -r old; do
    rm -f -- "$old"
    echo "backup: removed $old"
done

if [ -n "$S3_URI" ]; then
    if ! command -v s3cmd >/dev/null 2>&1; then
        echo "backup: ARGONAUTH_BACKUP_S3_URI is set but s3cmd is not installed (deploy/install.sh installs it); the dump is local only" >&2
        exit 1
    fi
    # The storage's key is handed to s3cmd in a root-only file that lasts as long as this
    # run, never on a command line. With no key in docker/.env, s3cmd's own configuration
    # on this machine is used.
    if [ -n "$S3_ACCESS_KEY" ]; then
        S3_CONFIG=$(umask 077; mktemp "$BACKUPS/.s3cmd.XXXXXX")
        trap 'rm -f -- "$S3_CONFIG"' EXIT
        trap 'exit 1' HUP INT TERM
        cat > "$S3_CONFIG" <<CONFIG
[default]
access_key = $S3_ACCESS_KEY
secret_key = $S3_SECRET_KEY
host_base = $S3_ENDPOINT
host_bucket = %(bucket)s.$S3_ENDPOINT
use_https = True
CONFIG
        s3() { s3cmd --config "$S3_CONFIG" "$@"; }
    else
        s3() { s3cmd "$@"; }
    fi
    s3 --quiet --acl-private put "$OUT" "${S3_URI%/}/"
    echo "backup: copied to ${S3_URI%/}/"
    # The copy must not be readable by the world. Said loudly, and the job fails, if it is.
    if s3 info "${S3_URI%/}/$(basename "$OUT")" | grep -i 'ACL' | grep -qi 'anon'; then
        echo "backup: ${S3_URI%/}/$(basename "$OUT") IS PUBLICLY READABLE. Make the folder private (docs/OPERATIONS.md, Backups)." >&2
        exit 1
    fi
    # The storage keeps the same number. Names sort by date, so the oldest come first.
    s3 ls "${S3_URI%/}/" | awk '{print $4}' | grep "/$INSTANCE-2[^/]*\.sql\.gz\(\.gpg\)\?\$" | sort | head -n -"$KEEP" | while read -r old; do
        s3 --quiet del "$old"
        echo "backup: removed $old"
    done
else
    echo "backup: ARGONAUTH_BACKUP_S3_URI is not set; the dump is on this machine only"
fi
