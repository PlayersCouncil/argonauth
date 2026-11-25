#!/bin/sh
# Installs Argonauth's scheduled jobs on this droplet, and says exactly what it installed.
#
#     sudo /srv/argonauth/deploy/install-cron.sh             install or update
#     sudo /srv/argonauth/deploy/install-cron.sh --remove    take them out again
#     /srv/argonauth/deploy/install-cron.sh --show           print what would be installed
#
# Everything scheduled for this Argonauth is in the one file this writes,
# /etc/cron.d/<instance> (/etc/cron.d/argonauth unless docker/.env names it otherwise;
# a second instance on the droplet gets its own file, log and backups).
# Nothing runs inside the containers on a timer.
# What each job is for, and how to check it ran: deploy/README.md, "Scheduled jobs".
set -eu

. "$(dirname "$0")/lib.sh"   # ROOT, INSTANCE, APP
CRON_FILE=${ARGONAUTH_CRON_FILE:-/etc/cron.d/$INSTANCE}
LOGROTATE_FILE=${ARGONAUTH_LOGROTATE_FILE:-/etc/logrotate.d/$INSTANCE}
LOG=/var/log/$INSTANCE-cron.log

cron_contents() {
    cat <<CRON
# Scheduled jobs of the Argonauth at $ROOT (instance "$INSTANCE").
# Written by $ROOT/deploy/install-cron.sh: edit that, not this.
# Times are the droplet's clock (UTC). Output goes to $LOG.
SHELL=/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# 03:30  Database backup: a dump to $ROOT/backups (and the DO Space, if configured)
30 3 * * *  root  $ROOT/deploy/backup.sh >> $LOG 2>&1

# 04:10  Delete accounts that never verified an email address in 7 days
10 4 * * *  root  docker exec $APP python manage.py prune_unverified >> $LOG 2>&1

# 04:20  Delete expired sessions, app tokens, rate-limit and cache rows and username holds, old Link API look-ups and old account-log lines
20 4 * * *  root  docker exec $APP python manage.py housekeeping >> $LOG 2>&1

# Every 5 minutes  Tell the other sites of account changes they could not be told of at the time
*/5 * * * *  root  docker exec $APP python manage.py send_notices >> $LOG 2>&1
CRON
}

logrotate_contents() {
    cat <<ROTATE
# Written by $ROOT/deploy/install-cron.sh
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
    echo "=== $CRON_FILE"; cron_contents
    echo "=== $LOGROTATE_FILE"; logrotate_contents
    exit 0 ;;
--remove)
    rm -f "$CRON_FILE" "$LOGROTATE_FILE"
    echo "Removed $CRON_FILE and $LOGROTATE_FILE. This Argonauth ($INSTANCE) now has no scheduled jobs."
    exit 0 ;;
"") ;;
*)  echo "usage: install-cron.sh [--show | --remove]" >&2; exit 2 ;;
esac

[ "$(id -u)" = 0 ] || { echo "install-cron: run with sudo (it writes $CRON_FILE)" >&2; exit 1; }
refuse_if_instance_is_another_checkouts
if [ -e "$CRON_FILE" ] && ! grep -q "^# Scheduled jobs of the Argonauth at $ROOT " "$CRON_FILE"; then
    echo "install-cron: $CRON_FILE is already there and belongs to another checkout:" >&2
    sed -n '1p' "$CRON_FILE" | sed 's/^/install-cron:     /' >&2
    echo "install-cron: give this checkout its own ARGONAUTH_INSTANCE in $ENV_FILE (deploy/README.md, A Second Instance)." >&2
    exit 1
fi
chmod +x "$ROOT/deploy/backup.sh" "$ROOT/deploy/restore.sh"

cron_contents > "$CRON_FILE.new"
chmod 644 "$CRON_FILE.new"
mv "$CRON_FILE.new" "$CRON_FILE"
logrotate_contents > "$LOGROTATE_FILE"
chmod 644 "$LOGROTATE_FILE"

echo "Installed $CRON_FILE:"
echo
grep -v '^$' "$CRON_FILE" | sed 's/^/    /'
echo
echo "Installed $LOGROTATE_FILE (keeps a year of $LOG, rotated monthly)."
echo
echo "cron picks the file up by itself within a minute; nothing needs restarting."
echo "To run a job now, copy its command from above. To check they ran:  tail -n 30 $LOG"
