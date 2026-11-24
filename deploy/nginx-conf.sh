#!/bin/sh
# Prints the host nginx site file for this Argonauth, filled in from its docker/.env:
# the host name (from ARGONAUTH_SITE_URL), the port, this checkout's folder, and the
# instance name. It only prints; putting the file in place is yours to do:
#
#     /srv/argonauth/deploy/nginx-conf.sh                      look at it
#     /srv/argonauth/deploy/nginx-conf.sh > /etc/nginx/sites-available/auth.lotrtcgpc.net.conf
#
# A second instance (its own checkout and docker/.env) gets its own file the same
# way, with nothing to edit by hand. deploy/README.md, "nginx".
set -eu
. "$(dirname "$0")/lib.sh"   # ROOT, setting, INSTANCE

SITE_URL=$(setting ARGONAUTH_SITE_URL)
PORT=$(setting ARGONAUTH_PORT)
HOST=$(printf '%s' "$SITE_URL" | sed -n 's|^https://\([A-Za-z0-9.-]*\)/*$|\1|p')
[ -n "$HOST" ] || { echo "nginx-conf: ARGONAUTH_SITE_URL in $ENV_FILE must be https://<host name>, not '$SITE_URL'" >&2; exit 1; }
case "$PORT" in ""|*[!0-9]*) echo "nginx-conf: ARGONAUTH_PORT in $ENV_FILE must be a number" >&2; exit 1 ;; esac

sed -e "s|@HOST@|$HOST|g" -e "s|@PORT@|$PORT|g" -e "s|@ROOT@|$ROOT|g" -e "s|@INSTANCE@|$INSTANCE|g" \
    "$ROOT/deploy/nginx/site.conf.template"
