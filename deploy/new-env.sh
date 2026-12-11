#!/bin/sh
# Starts a server's docker/.env: copies docker/.env.prod.example there, readable by root
# only, and fills in every secret that an installation makes up for itself (the two keys,
# the database passwords, and the secrets shared with each of the other sites). What is
# left to fill in is at the top of the file, in order.
#
#     /srv/argonauth/deploy/new-env.sh
#
# Run once. It never touches a docker/.env that is already there.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
EXAMPLE="$ROOT/docker/.env.prod.example"
ENV_FILE="$ROOT/docker/.env"

if [ -e "$ENV_FILE" ]; then
    echo "new-env: $ENV_FILE is already there; nothing done." >&2
    echo "new-env: to start over, move it away first (it holds this installation's keys)." >&2
    exit 1
fi

random() {  # 64 letters and digits: safe in a .env file, an address and a shell
    LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 64
}

# The lines an installation makes up for itself, blank in the example. A commented-out
# line is filled in too, so that a site's block is ready the day it is uncommented.
SECRETS='ARGONAUTH_SECRET_KEY|ARGONAUTH_MFA_KEY|MARIADB_ROOT_PASSWORD|MARIADB_PASSWORD|ARGONAUTH_CLIENT_[A-Z]*_SECRET|ARGONAUTH_NOTIFY_SECRET_[A-Z]*'

umask 077
: > "$ENV_FILE.new"
while IFS= read -r line || [ -n "$line" ]; do
    if printf '%s\n' "$line" | grep -Eq "^#?($SECRETS)=\$"; then
        line="$line$(random)"
    fi
    printf '%s\n' "$line" >> "$ENV_FILE.new"
done < "$EXAMPLE"
mv "$ENV_FILE.new" "$ENV_FILE"

echo "Wrote $ENV_FILE (readable by root only), with its secrets filled in."
echo
echo "Now edit it, from the top:"
echo
echo "    nano $ENV_FILE"
echo
echo "Sections 1 and 2 (this site, its first admin, outgoing mail) are required; section 3"
echo "is one block to uncomment for each site that signs people in here. Then:"
echo
echo "    cd $ROOT/docker && docker compose up -d --build"
