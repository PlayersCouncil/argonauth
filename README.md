# Argonauth

The Player's Council account: one sign-in for Gemp, Red Book, the wiki and the forum.
A small Django + django-allauth site, served at `auth.lotrtcgpc.net`.

- What it is and why: `migration/mellon-plan/` (the specs, kept outside this repo).

**Status: milestone 1 (the contract).** It signs people in and is a working sign-in provider
for other apps: the claims, the `links` scope and the Link API of `mellon-plan/02` are built
and tested. App integrators start at [`docs/INTEGRATING.md`](docs/INTEGRATING.md). The pages
are still a placeholder skin (milestone 2), and it is not yet hardened or ready for a
droplet (3 and 4).

## Run It Locally

Needs Docker with Compose. Once, to choose the local settings:

    cd docker
    copy .env.local.example .env

(`cp` on Linux and macOS.) From then on, every start and rebuild is the same command, from
the `docker` folder:

    docker compose up --build

| Address | What |
|---|---|
| http://localhost:1630 | Argonauth |
| http://localhost:1631 | Mailpit: every email the site sends lands here |
| `localhost:3310` | MariaDB (`argonauth` / `local-only`, `root` / `local-only-root`) |

Sign up, open Mailpit, follow the verification link, sign in.

The admin is at http://localhost:1630/admin: sign in as `admin` / `argonauth-dev-password`.

The database lives in `docker/database/`, the collected CSS/JS in `docker/static/` and the
token signing key in `docker/secrets/`: plain folders, bind-mounted into the containers and ignored by git, so they survive rebuilds and
can be looked at or copied from the host. To start over with an empty database, stop the
stack (`docker compose down`) and delete `docker/database/`.

On Linux, two of those folders must belong to the container's user before the first start
(`mkdir -p static secrets && sudo chown 10001:10001 static secrets`); if they do not, the
container stops and prints that command. Docker Desktop on Windows needs nothing.

The local stack seeds itself with test people, links and app registrations at every start;
they are listed in [`docs/INTEGRATING.md`](docs/INTEGRATING.md), along with the reference
client (`python client/reference_client.py`, then http://localhost:1632) that signs in
against it.

To try Discord or Google locally, fill in their IDs and secrets in `docker/.env`; the
callback URLs to register are listed there.

### One Compose File, Several `.env` Examples

`docker/docker-compose.yml` is the only compose file. Where it is running is decided by
`docker/.env`, which is never committed and is copied from one of:

| Example | For | Differences |
|---|---|---|
| `.env.local.example` | A dev box | Throwaway secrets, debug on, Mailpit, migrations applied at start |
| `.env.prod.example` | The droplet | Blanks to fill in, no Mailpit, migrations by hand |

A setting the app reads must appear in three places: both examples, and the `environment:`
list of the `argonauth` service. That list is deliberate: each container gets only the
settings it needs, so the app never holds the database root password.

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
| `app/oidc/` | The sign-in provider: the endpoints that exist (listed by hand), the claims, client registration |
| `app/links/` | Linked old accounts: the rules, the Link API, the audit log |
| `client/reference_client.py` | A complete app integration in one file |
| `app/templates/`, `app/static/` | Every page is ours; allauth's are overridden |
| `docker/docker-compose.yml` | `argonauth` + `argonauth_db` (+ Mailpit locally), published on 127.0.0.1 only |
| `docker/.env.*.example` | The settings for each place it runs |
| `docker/entrypoint.sh` | Container start |
| `Dockerfile` | The image. At the repo root because the build needs `app/` and `requirements.txt` |
| `tests/` | `pytest` |
| `.github/workflows/ci.yml` | Tests + dependency audit on every push and weekly |

## Dependencies

`requirements.in` lists the direct runtime dependencies; `requirements.txt` is the locked,
hashed result. After editing a `.in` file:

    pip-compile --generate-hashes --allow-unsafe -o requirements.txt requirements.in
    pip-compile --generate-hashes --allow-unsafe -o requirements-dev.txt requirements-dev.in

## Registering An App

Apps that may sign people in are created and changed by one command and nothing else; the
admin can look but not touch. Every client gets the same single flow and exact redirect
addresses.

    docker exec argonauth python manage.py client save gemp --name "Gemp" --system gemp --visible gemp --redirect-uri https://play.lotrtcgpc.net/gemp-lotr-server/argonauth/callback
    docker exec argonauth python manage.py client list
    docker exec argonauth python manage.py client rotate-secret gemp

`save` prints the secret once, when the client is first created; it is stored hashed.
Running `save` again replaces the settings and keeps the secret. `--system` is the system
the app may assert links for; `--visible` (repeatable, `gemp` or `gemp:primary`) is whose
links it is shown.

## First Start On The Droplet

Not a full runbook yet (milestone 4 adds nginx, cron, backups and the launch checklist).
These are the steps the container itself insists on, each a deliberate act:

    cd /srv/argonauth/docker
    cp .env.prod.example .env && chmod 600 .env && nano .env
    mkdir -p database static secrets && chown 10001:10001 static secrets && chmod 700 secrets
    docker compose build
    docker compose run --rm argonauth python manage.py migrate
    docker compose run --rm argonauth python manage.py createcachetable
    docker compose run --rm argonauth python manage.py generate_signing_key
    docker compose up -d

`generate_signing_key` writes `secrets/oidc_signing_key.pem` and refuses to overwrite one.
Back that file up somewhere that is not the droplet: replacing it breaks every app's logins.

## Upgrading

Locally, database migrations are applied at container start (`ARGONAUTH_AUTO_MIGRATE=1` in
`.env.local.example`). On the droplet they are never applied silently: the container refuses
to start if the database is behind the code, and says so in its log.

    cd /srv/argonauth/docker
    git pull
    docker compose build
    docker compose run --rm argonauth python manage.py migrate
    docker compose up -d

## Deploying, Scheduled Jobs, Backups

Not written yet (milestone 4). They will live in `deploy/` with their own README: an install
script that puts the host cron entries in place and reports what it installed, the backup
script, the nginx site file and the upgrade runbook. Until that exists, nothing here should
be run on a droplet.
