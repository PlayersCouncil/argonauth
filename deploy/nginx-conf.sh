#!/bin/sh
# Prints the host nginx site file for this Argonauth, filled in from its docker/.env:
# the host name (from ARGONAUTH_SITE_URL), the port, this checkout's folder, the
# instance name, the limits on the apps' calls (ARGONAUTH_NGINX_*), and the snippet that
# holds this server's listen and certificate lines (ARGONAUTH_NGINX_SSL_SNIPPET). It only
# prints; putting the file in place is yours to do:
#
#     /srv/argonauth/deploy/nginx-conf.sh                      look at it
#     /srv/argonauth/deploy/nginx-conf.sh > /etc/nginx/sites-available/auth.example.org.conf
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

# The limits on the apps' own calls (docker/.env, "Limits on the apps' own servers")
TOKEN_RATE=$(setting ARGONAUTH_NGINX_TOKEN_RATE 10)
TOKEN_BURST=$(setting ARGONAUTH_NGINX_TOKEN_BURST 50)
LINK_API_RATE=$(setting ARGONAUTH_NGINX_LINK_API_RATE 20)
LINK_API_BURST=$(setting ARGONAUTH_NGINX_LINK_API_BURST 400)
# The nginx snippet with this server's "listen 443 ssl" and certificate lines, as an include
# line names it (relative to /etc/nginx): one per droplet, so it has no default
SSL_SNIPPET=$(setting ARGONAUTH_NGINX_SSL_SNIPPET)
case "$SSL_SNIPPET" in
    "") echo "nginx-conf: set ARGONAUTH_NGINX_SSL_SNIPPET in $ENV_FILE to the nginx snippet holding this server's listen and certificate lines (for example snippets/ssl-example.org.conf)" >&2; exit 1 ;;
    *[!A-Za-z0-9._/-]*) echo "nginx-conf: ARGONAUTH_NGINX_SSL_SNIPPET in $ENV_FILE must be a file name (letters, digits, . _ - /), not '$SSL_SNIPPET'" >&2; exit 1 ;;
esac

for pair in "ARGONAUTH_NGINX_TOKEN_RATE=$TOKEN_RATE" "ARGONAUTH_NGINX_TOKEN_BURST=$TOKEN_BURST" \
            "ARGONAUTH_NGINX_LINK_API_RATE=$LINK_API_RATE" "ARGONAUTH_NGINX_LINK_API_BURST=$LINK_API_BURST"; do
    case "${pair#*=}" in ""|*[!0-9]*|0) echo "nginx-conf: ${pair%%=*} in $ENV_FILE must be a whole number above 0" >&2; exit 1 ;; esac
done

sed -e "s|@SSL_SNIPPET@|$SSL_SNIPPET|g" -e "s|@HOST@|$HOST|g" -e "s|@PORT@|$PORT|g" -e "s|@ROOT@|$ROOT|g" -e "s|@INSTANCE@|$INSTANCE|g" \
    -e "s|@TOKEN_RATE@|$TOKEN_RATE|g" -e "s|@TOKEN_BURST@|$TOKEN_BURST|g" \
    -e "s|@LINK_API_RATE@|$LINK_API_RATE|g" -e "s|@LINK_API_BURST@|$LINK_API_BURST|g" \
    "$ROOT/deploy/nginx/site.conf.template"
