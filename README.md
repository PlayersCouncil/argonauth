# Argonauth

The Player's Council account: one sign-in for Gemp, Red Book, the wiki and the forum.
A small Django + django-allauth site, served at `auth.lotrtcgpc.net`.

- What it is and why: `migration/mellon-plan/` (the specs, kept outside this repo).

**Status: milestone 0 (skeleton).** Sign-up, email verification, sign-in and a profile page
work, on a placeholder skin. It is not yet a sign-in provider for other apps (milestone 1),
the pages are not designed (milestone 2), and it is not hardened or deployable (3 and 4).

## Run It Locally

Needs Docker with Compose 2.24 or newer. No `.env` is needed.

    docker compose -f docker-compose.yml -f docker-compose.local.yml up --build

| Address | What |
|---|---|
| http://localhost:1630 | Argonauth |
| http://localhost:1631 | Mailpit: every email the site sends lands here |
| `localhost:3310` | MariaDB (`argonauth` / `local-only`) |

Sign up, open Mailpit, follow the verification link, sign in.

An admin login for http://localhost:1630/admin:

    docker exec -it argonauth python manage.py createsuperuser

Start over with an empty database:

    docker compose -f docker-compose.yml -f docker-compose.local.yml down -v

To try Discord or Google locally, put `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` (and the
Google pair) in a `.env` beside the compose files; callback URLs are in `.env.example`, with
`http://localhost:1630` in place of the production address.

## Tests

    pip install --require-hashes -r requirements-dev.txt
    python -m pytest

Runs on SQLite by default so it works anywhere. To run against MariaDB, as CI does, with the
local stack up:

    ARGONAUTH_DB_ENGINE=mariadb ARGONAUTH_DB_HOST=127.0.0.1 ARGONAUTH_DB_PORT=3310 \
    ARGONAUTH_DB_USER=root ARGONAUTH_DB_PASSWORD=local-only-root python -m pytest

(PowerShell: set each with `$env:NAME = "value"` first.) Browser tests (Playwright) arrive
with the pages in milestone 2.

## Layout

| | |
|---|---|
| `app/argonauth/settings.py` | Every behaviour choice. One module for all environments; what differs comes from the environment, and unsafe combinations refuse to start |
| `app/accounts/` | The account: permanent random ID, username, display name, language |
| `app/templates/`, `app/static/` | Every page is ours; allauth's are overridden |
| `docker-compose.yml` | The droplet's shape: `argonauth` + `argonauth_db`, published on 127.0.0.1 only |
| `docker-compose.local.yml` | Local overrides: throwaway secrets, named volumes, Mailpit |
| `docker/entrypoint.sh` | Container start |
| `tests/` | `pytest` |
| `.github/workflows/ci.yml` | Tests + dependency audit on every push and weekly |

## Dependencies

`requirements.in` lists the direct runtime dependencies; `requirements.txt` is the locked,
hashed result. After editing a `.in` file:

    pip-compile --generate-hashes --allow-unsafe -o requirements.txt requirements.in
    pip-compile --generate-hashes --allow-unsafe -o requirements-dev.txt requirements-dev.in

## Database Migrations

Locally they are applied at container start (`ARGONAUTH_AUTO_MIGRATE=1` in the local
override). On the droplet they are never applied silently: the container refuses to start
if the database is behind the code, and says so in its log. The upgrade step will be in the
deploy runbook (milestone 4):

    docker compose run --rm argonauth python manage.py migrate

## Deploying, Scheduled Jobs, Backups

Not written yet (milestone 4). They will live in `deploy/` with their own README: an install
script that puts the host cron entries in place and reports what it installed, the backup
script, the nginx site file and the upgrade runbook. Until that exists, nothing here should
be run on a droplet.
