# Shared by the scripts in this folder (sourced, not run).
#
# Finds this checkout and reads which Argonauth it is from docker/.env, so that
# two instances on one droplet (auth and dev-auth, each its own checkout) never
# touch each other's containers, cron file, log or backups:
#
#   ROOT          this checkout, e.g. /srv/argonauth or /srv/argonauth_dev
#   ENV_FILE      $ROOT/docker/.env
#   INSTANCE      ARGONAUTH_INSTANCE from it ("argonauth" if unset)
#   APP, DB       the container names: $INSTANCE and ${INSTANCE}_db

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
