#!/bin/sh
# Installs what an Argonauth needs from the machine it runs on, outside its containers:
# the nginx site file that puts it on the web, and the nightly database backup. Says
# exactly what it installed. Safe to run again: after changing docker/.env, and after a
# git pull that changed anything in deploy/.
#
#     sudo /srv/argonauth/deploy/install.sh             install or update
#     sudo /srv/argonauth/deploy/install.sh --show      print what would be installed; changes nothing
#     sudo /srv/argonauth/deploy/install.sh --remove    take it all out again
#
# Everything is named after this checkout's instance (ARGONAUTH_INSTANCE in docker/.env)
# or its host name, so a second instance on the machine installs its own beside the first:
#
#     /etc/nginx/sites-available/<host name>.conf, linked from sites-enabled
#     /etc/cron.d/<instance>            one job: deploy/backup.sh, nightly
#     /etc/logrotate.d/<instance>       for /var/log/<instance>-cron.log
#     docker/secrets/backup-passphrase  what the dumps are encrypted with, made once
#
# The other scheduled jobs run in a container of their own (app/jobs.py), not from here.
set -eu

. "$(dirname "$0")/lib.sh"   # ROOT, ENV_FILE, setting, INSTANCE, APP, PASSPHRASE_FILE
NGINX_DIR=${ARGONAUTH_NGINX_DIR:-/etc/nginx}
CRON_FILE=${ARGONAUTH_CRON_FILE:-/etc/cron.d/$INSTANCE}
LOGROTATE_FILE=${ARGONAUTH_LOGROTATE_FILE:-/etc/logrotate.d/$INSTANCE}
LOG=/var/log/$INSTANCE-cron.log

SITE_URL=$(setting ARGONAUTH_SITE_URL)
HOST=$(printf '%s' "$SITE_URL" | sed -n 's|^https://\([A-Za-z0-9.-]*\)/*$|\1|p')
[ -n "$HOST" ] || { echo "install: ARGONAUTH_SITE_URL in $ENV_FILE must be https://<host name>, not '$SITE_URL'" >&2; exit 1; }
SITE_FILE="$NGINX_DIR/sites-available/$HOST.conf"
SITE_LINK="$NGINX_DIR/sites-enabled/$HOST.conf"
MARK="# Argonauth at $HOST (instance \"$INSTANCE\", checkout $ROOT)."

cron_contents() {
    cat <<CRON
# Scheduled jobs of the Argonauth at $ROOT (instance "$INSTANCE").
# Written by $ROOT/deploy/install.sh: edit that, not this.
# Times are this machine's clock. Output goes to $LOG.
SHELL=/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# 03:30  Database backup: an encrypted dump to $ROOT/backups (and to S3 storage, if docker/.env names one)
30 3 * * *  root  $ROOT/deploy/backup.sh >> $LOG 2>&1
CRON
}

logrotate_contents() {
    cat <<ROTATE
# Written by $ROOT/deploy/install.sh
$LOG {
    monthly
    rotate 12
    compress
    missingok
    notifempty
}
ROTATE
}

case "${1:-}" in
--show)
    echo "=== $SITE_FILE (linked from $SITE_LINK)"
    echo "(deploy/nginx-conf.sh prints it)"
    echo "=== $CRON_FILE"; cron_contents
    echo "=== $LOGROTATE_FILE"; logrotate_contents
    echo "=== $PASSPHRASE_FILE"
    if [ -s "$PASSPHRASE_FILE" ]; then echo "(already there; left as it is)"; else echo "(would be made: one long random line, readable by root only)"; fi
    exit 0 ;;
--remove)
    [ "$(id -u)" = 0 ] || { echo "install: run with sudo" >&2; exit 1; }
    # Only what this checkout installed: a checkout whose docker/.env was copied from
    # another's must not take the other's site off the web
    refuse_if_instance_is_another_checkouts
    if [ -e "$SITE_FILE" ] && ! grep -qxF "$MARK" "$SITE_FILE"; then
        echo "install: $SITE_FILE was not written for this checkout; nothing removed:" >&2
        sed -n '1p' "$SITE_FILE" | sed 's/^/install:     /' >&2
        exit 1
    fi
    if [ -e "$CRON_FILE" ] && ! grep -q "^# Scheduled jobs of the Argonauth at $ROOT " "$CRON_FILE"; then
        echo "install: $CRON_FILE belongs to another checkout; nothing removed:" >&2
        sed -n '1p' "$CRON_FILE" | sed 's/^/install:     /' >&2
        exit 1
    fi
    rm -f "$CRON_FILE" "$LOGROTATE_FILE" "$SITE_LINK" "$SITE_FILE"
    echo "Removed $CRON_FILE, $LOGROTATE_FILE and the nginx site file for $HOST."
    echo "Left alone: $PASSPHRASE_FILE (the dumps in $ROOT/backups cannot be read without it)."
    if command -v nginx >/dev/null 2>&1 && nginx -t >/dev/null 2>&1; then
        systemctl reload nginx 2>/dev/null || nginx -s reload
        echo "nginx reloaded: $HOST is no longer served."
    fi
    exit 0 ;;
"") ;;
*)  echo "usage: install.sh [--show | --remove]" >&2; exit 2 ;;
esac

# Root, unless every place it writes to has been pointed somewhere else (as the tests do)
if [ "$(id -u)" != 0 ] && { [ -z "${ARGONAUTH_NGINX_DIR:-}" ] || [ -z "${ARGONAUTH_CRON_FILE:-}" ] || [ -z "${ARGONAUTH_LOGROTATE_FILE:-}" ]; }; then
    echo "install: run with sudo (it writes to $NGINX_DIR and $CRON_FILE)" >&2
    exit 1
fi
refuse_if_instance_is_another_checkouts

# --- nginx -----------------------------------------------------------------------------
# Everything is checked before the first file is touched, and a site file that nginx does
# not accept is taken out again: nginx keeps serving what it served before.
command -v nginx >/dev/null 2>&1 || { echo "install: nginx is not installed on this machine (apt install nginx)" >&2; exit 1; }
[ -d "$NGINX_DIR/sites-available" ] && [ -d "$NGINX_DIR/sites-enabled" ] || {
    echo "install: $NGINX_DIR/sites-available and sites-enabled are expected, as Debian and Ubuntu lay nginx out" >&2; exit 1; }
WORK=$(mktemp -d)
trap 'rm -rf -- "$WORK"' EXIT
RENDERED="$WORK/site.conf"
"$ROOT/deploy/nginx-conf.sh" > "$RENDERED"
for snippet in "$(setting ARGONAUTH_NGINX_SSL_SNIPPET)" snippets/proxy.conf; do
    [ -r "$NGINX_DIR/$snippet" ] && continue
    echo "install: the site file includes $NGINX_DIR/$snippet, which is not there." >&2
    if [ "$snippet" = snippets/proxy.conf ]; then
        echo "install: it is this machine's usual proxy headers. It must pass on the visitor's address and the scheme:" >&2
        echo "install:     proxy_set_header Host \$host;" >&2
        echo "install:     proxy_set_header X-Real-IP \$remote_addr;" >&2
        echo "install:     proxy_set_header X-Forwarded-Proto \$scheme;" >&2
    else
        echo "install: ARGONAUTH_NGINX_SSL_SNIPPET in $ENV_FILE names it: the snippet with this server's \"listen 443 ssl\" and certificate lines." >&2
    fi
    exit 1
done
# Another file already serving this host name (one put there by hand, say) would clash with ours
for other in "$NGINX_DIR"/sites-enabled/*; do
    [ -e "$other" ] || continue
    [ "$(readlink -f "$other")" = "$(readlink -f "$SITE_FILE" 2>/dev/null || echo "$SITE_FILE")" ] && continue
    if grep -Eq "^[[:space:]]*server_name[[:space:]]+([^;]*[[:space:]])?$(printf '%s' "$HOST" | sed 's/\./\\./g')([[:space:]][^;]*)?;" "$other"; then
        echo "install: $other already serves $HOST. Remove it (and the file it links to) first: this script" >&2
        echo "install: keeps the site file at $SITE_FILE." >&2
        exit 1
    fi
done
if [ -e "$SITE_FILE" ] && ! grep -qxF "$MARK" "$SITE_FILE"; then
    echo "install: $SITE_FILE is already there and was not written for this checkout:" >&2
    sed -n '1p' "$SITE_FILE" | sed 's/^/install:     /' >&2
    exit 1
fi

BEFORE=
if [ -e "$SITE_FILE" ]; then
    BEFORE="$SITE_FILE.before"
    cp -p "$SITE_FILE" "$BEFORE"
fi
cp "$RENDERED" "$SITE_FILE"
chmod 644 "$SITE_FILE"
ln -sf "../sites-available/$HOST.conf" "$SITE_LINK"
if ! nginx -t 2>"$WORK/nginx-test"; then
    sed 's/^/install:     /' "$WORK/nginx-test" >&2
    if [ -n "$BEFORE" ]; then
        mv "$BEFORE" "$SITE_FILE"
        echo "install: nginx did not accept the new site file (above). The one from before is back in place" >&2
    else
        rm -f "$SITE_FILE" "$SITE_LINK"
        echo "install: nginx did not accept the site file (above), so it has been taken out again" >&2
    fi
    echo "install: and nginx was not reloaded: it is serving what it served before. Nothing else was installed." >&2
    exit 1
fi
[ -z "$BEFORE" ] || rm -f "$BEFORE"
systemctl reload nginx 2>/dev/null || nginx -s reload
echo "nginx: installed $SITE_FILE, enabled it, and reloaded nginx."
echo "       https://$HOST is proxied to 127.0.0.1:$(setting ARGONAUTH_PORT), with /static/ served from $ROOT/docker/static."

# --- The nightly backup ------------------------------------------------------------------
if [ -e "$CRON_FILE" ] && ! grep -q "^# Scheduled jobs of the Argonauth at $ROOT " "$CRON_FILE"; then
    echo "install: $CRON_FILE is already there and belongs to another checkout:" >&2
    sed -n '1p' "$CRON_FILE" | sed 's/^/install:     /' >&2
    echo "install: give this checkout its own ARGONAUTH_INSTANCE in $ENV_FILE (deploy/README.md, A Second Instance)." >&2
    exit 1
fi
chmod +x "$ROOT/deploy/backup.sh" "$ROOT/deploy/restore.sh"
command -v gpg >/dev/null 2>&1 || { echo "install: gpg is not installed, and the dumps are encrypted with it (apt install gnupg)" >&2; exit 1; }
mkdir -p "$(dirname "$PASSPHRASE_FILE")"
# The folder it is in belongs to the app's container, which could put a link there in the
# file's place: nothing below follows one
if [ -L "$PASSPHRASE_FILE" ]; then
    echo "install: $PASSPHRASE_FILE is a link, not a file. Something has replaced it: find out what before going on." >&2
    exit 1
fi
if [ -s "$PASSPHRASE_FILE" ]; then
    echo "backup: $PASSPHRASE_FILE is already there; left as it is."
else
    (umask 077; LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 64 > "$PASSPHRASE_FILE"; echo >> "$PASSPHRASE_FILE")
    echo "backup: made $PASSPHRASE_FILE, which the dumps are encrypted with."
fi
chown -h root:root "$PASSPHRASE_FILE" 2>/dev/null || true
chmod 600 "$PASSPHRASE_FILE"
if [ -n "$(setting ARGONAUTH_BACKUP_S3_URI)" ] && ! command -v s3cmd >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
        echo "backup: ARGONAUTH_BACKUP_S3_URI is set and s3cmd is not installed; installing it (apt-get install s3cmd)."
        apt-get install -y s3cmd >/dev/null
    else
        echo "install: ARGONAUTH_BACKUP_S3_URI is set and s3cmd is not installed. Install s3cmd, then run this again." >&2
        exit 1
    fi
fi

cron_contents > "$CRON_FILE.new"
chmod 644 "$CRON_FILE.new"
mv "$CRON_FILE.new" "$CRON_FILE"
logrotate_contents > "$LOGROTATE_FILE"
chmod 644 "$LOGROTATE_FILE"
echo "backup: installed $CRON_FILE (03:30 nightly, output to $LOG) and $LOGROTATE_FILE."
if [ -n "$(setting ARGONAUTH_BACKUP_S3_URI)" ]; then
    echo "        Each dump is also copied to $(setting ARGONAUTH_BACKUP_S3_URI)."
else
    echo "        Dumps stay on this machine: ARGONAUTH_BACKUP_S3_URI in $ENV_FILE is empty."
fi
echo
echo "Keep a copy of two things somewhere that is not this machine:"
echo "    $ENV_FILE"
echo "    $ROOT/docker/secrets/"
echo "Without them the database and its backups cannot be read, and every app's sign-in breaks."
echo
echo "To try the backup now:  sudo $ROOT/deploy/backup.sh"
