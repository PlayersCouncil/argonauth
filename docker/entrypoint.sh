#!/bin/sh
# Container start. Nothing is done to the database unless asked for:
# on the droplet, migrations are a deliberate step (see README, "Upgrading").
set -eu
cd /srv/app

if [ "${ARGONAUTH_AUTO_MIGRATE:-0}" = "1" ]; then
    echo "entrypoint: ARGONAUTH_AUTO_MIGRATE=1, applying migrations"
    python manage.py migrate --noinput
    python manage.py createcachetable
else
    # Fails loudly, and stops the container, if the database is behind the code
    python manage.py migrate --check --noinput || {
        echo "entrypoint: the database has unapplied migrations. Run them (README, 'Upgrading') and start again." >&2
        exit 1
    }
fi

# Static files into the folder host nginx serves (a mounted volume)
python manage.py collectstatic --noinput --clear >/dev/null

# --forwarded-allow-ips: the port is published on 127.0.0.1 only, so host nginx is the only client
exec gunicorn argonauth.wsgi \
    --bind 0.0.0.0:8000 \
    --workers 1 --threads 4 \
    --worker-tmp-dir /tmp \
    --access-logfile - \
    --forwarded-allow-ips '*'
