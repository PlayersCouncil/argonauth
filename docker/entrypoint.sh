#!/bin/sh
# Container start. Nothing is done to the database unless asked for:
# on the droplet, migrations are a deliberate step (deploy/README.md, "Upgrading").
set -eu
cd /srv/app

# Given a command, run that instead of serving:
#   docker compose run --rm argonauth python manage.py migrate
if [ $# -gt 0 ]; then
    exec "$@"
fi

# docker/static and docker/secrets on the host. On Linux they must belong to
# this container's user; Docker Desktop (Windows, macOS) does not care.
for dir in /srv/static /srv/secrets; do
    if ! [ -w "$dir" ]; then
        name=$(basename "$dir")
        echo "entrypoint: cannot write to $dir. On the host, in the docker folder, run:" >&2
        echo "entrypoint:     mkdir -p $name && sudo chown $(id -u):$(id -g) $name" >&2
        exit 1
    fi
done

if [ "${ARGONAUTH_AUTO_MIGRATE:-0}" = "1" ]; then
    echo "entrypoint: ARGONAUTH_AUTO_MIGRATE=1, applying migrations"
    python manage.py migrate --noinput
    python manage.py createcachetable
else
    # Fails loudly, and stops the container, if the database is behind the code
    python manage.py migrate --check --noinput || {
        echo "entrypoint: the database has unapplied migrations. Run them (deploy/README.md, 'Upgrading') and start again." >&2
        exit 1
    }
fi

# The token signing key lives in the mounted secrets folder (docker/secrets).
# Locally it is made on first start. On the droplet making it is a deliberate
# step: it must be backed up, and it must never be silently replaced.
if [ "${ARGONAUTH_LOCAL:-0}" = "1" ]; then
    python manage.py generate_signing_key --if-missing
elif ! [ -s "${ARGONAUTH_SIGNING_KEY_FILE:-/srv/secrets/oidc_signing_key.pem}" ]; then
    echo "entrypoint: there is no token signing key. Create it once (deploy/README.md, 'First Start'):" >&2
    echo "entrypoint:     docker compose run --rm argonauth python manage.py generate_signing_key" >&2
    exit 1
fi

if [ "${ARGONAUTH_SEED_DEV:-0}" = "1" ]; then
    python manage.py seed_dev
fi

# Static files into the folder host nginx serves (docker/static on the host)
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
