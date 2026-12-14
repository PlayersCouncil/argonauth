# Shared by the scripts in this folder (sourced, not run).
#
# Finds this checkout and reads which Argonauth it is from docker/.env, so that
# two instances on one machine (a live site and a test copy, each its own checkout) never
# touch each other's containers, cron file, log or backups:
#
#   ROOT          this checkout, e.g. /srv/argonauth or /srv/argonauth_dev
#   ENV_FILE      $ROOT/docker/.env
#   INSTANCE      ARGONAUTH_INSTANCE from it ("argonauth" if unset)
#   APP, DB       the container names: $INSTANCE and ${INSTANCE}_db
#   PASSPHRASE_FILE  what the nightly dumps are encrypted with: one long line, readable by
#                 root only, made by install.sh. It lives in docker/secrets so that the
#                 one folder to copy off the machine holds it too.
#   EMPTY_TABLES  tables whose rows are never backed up and are emptied by a restore:
#                 signed-in sessions, app tokens, recognised browsers, rate-limit counters,
#                 the cache

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENV_FILE="$ROOT/docker/.env"

setting() {  # setting NAME [default]: read one value from docker/.env without running it as shell
    value=$(sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 | sed 's/[[:space:]]*#.*$//')
    printf '%s' "${value:-${2:-}}"
}

[ -r "$ENV_FILE" ] || { echo "$(basename "$0"): cannot read $ENV_FILE" >&2; exit 1; }
INSTANCE=$(setting ARGONAUTH_INSTANCE argonauth)
case "$INSTANCE" in
    *[!a-z0-9_]*|"") echo "$(basename "$0"): ARGONAUTH_INSTANCE in $ENV_FILE must be lower-case letters, digits and underscores" >&2; exit 1 ;;
esac
APP=$INSTANCE
DB=${INSTANCE}_db
PASSPHRASE_FILE="$ROOT/docker/secrets/backup-passphrase"
EMPTY_TABLES="django_session usersessions_usersession allauth_idp_oidc_token accounts_ratecount accounts_recognisedbrowser argonauth_cache"

# Two checkouts left with the same ARGONAUTH_INSTANCE would share containers, a cron file
# and backups: the second one started would take the first one's over. Called by the
# scripts a person runs (install.sh, restore.sh) before they change anything.
refuse_if_instance_is_another_checkouts() {
    owner=$(docker inspect -f '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}' "$APP" 2>/dev/null || true)
    [ -n "$owner" ] || return 0
    if [ "$(cd "$owner" 2>/dev/null && pwd -P)" != "$(cd "$ROOT/docker" && pwd -P)" ]; then
        echo "$(basename "$0"): the container \"$APP\" belongs to the checkout at ${owner%/docker}, not this one ($ROOT)." >&2
        echo "$(basename "$0"): give this checkout its own ARGONAUTH_INSTANCE in $ENV_FILE (deploy/README.md, A Second Instance)." >&2
        exit 1
    fi
}
