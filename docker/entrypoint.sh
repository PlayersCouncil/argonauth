#!/bin/sh
# Container start. Starting the container is the whole of setting an installation up and
# of upgrading it: everything it needs done first is done here, every time, and each step
# does nothing when there is nothing to do.
set -eu
cd /srv/app

# Given a command, run that instead of serving:
#   docker compose run --rm argonauth python manage.py erase_account ...
# The scheduled jobs' container is started this way (python jobs.py).
if [ $# -gt 0 ]; then
    exec "$@"
fi

# docker/static and docker/secrets on the host, which the argonauth_init service hands to
# this container's user before every start. Checked all the same, so that a folder that
# cannot be written stops the container here with a reason, not later with a traceback.
for dir in /srv/static /srv/secrets; do
    if ! [ -w "$dir" ]; then
        name=$(basename "$dir")
        echo "entrypoint: cannot write to $dir (docker/$name on the host). Give it to this container's user:" >&2
        echo "entrypoint:     sudo chown $(id -u):$(id -g) docker/$name" >&2
        exit 1
    fi
done

# Migrations, the token signing key, reserved usernames, the apps and the first admin that
# docker/.env declares: app/accounts/management/commands/prepare.py
python manage.py prepare

if [ "${ARGONAUTH_SEED_DEV:-0}" = "1" ]; then
    python manage.py seed_dev
fi

# Static files into the folder the web server in front serves (docker/static on the host)
python manage.py collectstatic --noinput --clear >/dev/null

# --forwarded-allow-ips: the port is published on 127.0.0.1 only, so host nginx is the only client
# --threads belongs with the password hasher's memory and mem_limit: app/argonauth/hashers.py
# The access log's format (visitor address, secret links blanked): app/argonauth/gunicorn_conf.py
exec gunicorn argonauth.wsgi \
    --config python:argonauth.gunicorn_conf \
    --bind 0.0.0.0:8000 \
    --workers 1 --threads 4 \
    --worker-tmp-dir /tmp \
    --access-logfile - \
    --no-control-socket \
    --forwarded-allow-ips '*'
