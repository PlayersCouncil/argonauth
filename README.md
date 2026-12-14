# Argonauth

The Player's Council account: one sign-in for GEMP, RedBook, the wiki and the forum. A
small Django + django-allauth site that signs people in itself (password, Discord,
Google, two-factor) and is the sign-in provider (OpenID Connect) for the Council's other
sites, with a record of which older accounts each person has linked.

| To | Read |
|---|---|
| Run it on your own machine | Below |
| Put it on a server | [`deploy/README.md`](deploy/README.md) |
| Look after a running one: admin tasks, backups, keys | [`docs/OPERATIONS.md`](docs/OPERATIONS.md) |
| Make an app sign people in with it | [`docs/INTEGRATING.md`](docs/INTEGRATING.md) |
| Translate it | [`docs/TRANSLATING.md`](docs/TRANSLATING.md) |

## Run It Locally

Needs Docker with Compose. Once, to choose the local settings (`cp` on Linux and macOS):

    cd docker
    copy .env.local.example .env

From then on, every start and rebuild is the same command, from the `docker` folder:

    docker compose up --build

| Address | What |
|---|---|
| http://localhost:1630 | Argonauth |
| http://localhost:1631 | Mailpit: every email the site sends lands here |
| `localhost:3310` | MariaDB (`argonauth` / `local-only`, `root` / `local-only-root`) |

Sign up, open Mailpit, follow the verification link, sign in.

The local copy seeds itself at every start with test people, links and app registrations
(GEMP and RedBook at their usual local ports, and the reference client): they are listed
in [`docs/INTEGRATING.md`](docs/INTEGRATING.md). One of the people is an admin: sign in at
http://localhost:1630/admin as `admin` / `argonauth-dev-password`. Staff must use
two-factor, so it then asks for a code. Either add the dev secret
`ARGONAUTHDEVADMINSECRETAAAAAAAAA` to an authenticator app once, or ask for the current code:

    docker exec argonauth python manage.py dev_admin_code

Things to know about a local copy:

- **It says that it is one.** Every page carries a yellow "Dev Login Only" strip, so that a
  tab left open on it is not taken for the real site.
- **Its data is in plain folders** beside the compose file, made at the first start and
  ignored by git: `docker/database/`, `docker/static/` and `docker/secrets/`. To start
  over with an empty database, `docker compose down` and delete `docker/database/`.
- **Social sign-in is a stand-in.** A pretend provider, "Dummy", shows a
  username-and-password page in place of Discord. Any username works and the password is
  not checked; `frodo` arrives as `frodo@example.com`, the seeded Frodo's address, which is
  how to see the "you already have an account" page. To try the real
  Discord or Google, fill in a development application's ID and secret in `docker/.env`;
  the callback addresses to register are listed there.
- **No default and no example names a real site.** The local example points at the other
  sites as they run on a dev machine; the server example leaves every address blank or as
  an `example.org` placeholder.

A setting the app reads must appear in three places: both `.env` examples, and the
`environment:` list in `docker/docker-compose.yml`. That list is deliberate: each container
is handed only the settings it needs, so the app never holds the database root password.

## Tests

Two suites.

**Unit and flow tests** need no browser and no running stack:

    pip install --require-hashes -r requirements.txt -r requirements-dev.txt
    python -m pytest

They run on SQLite by default so they work anywhere. To run them against MariaDB, as CI
does, with the local stack up:

    ARGONAUTH_DB_ENGINE=mariadb ARGONAUTH_DB_HOST=127.0.0.1 ARGONAUTH_DB_PORT=3310 \
    ARGONAUTH_DB_USER=root ARGONAUTH_DB_PASSWORD=local-only-root python -m pytest

(PowerShell: set each with `$env:NAME = "value"` first.)

**Browser tests** (Playwright) drive a real browser through every page and workflow against
the running local stack: sign-up and verification (reading the emails from Mailpit),
sign-in, password reset, profile, email addresses, two-factor, sessions, linked accounts,
social sign-up and connecting, the "you already have an account" flow, and an app signing
in through the reference client.

    python -m playwright install chromium firefox        (once)
    cd docker && docker compose up --build       (leave running, in another terminal)
    python -m pytest e2e

Each test makes its own person with a random name, so the suite can be run repeatedly
against the same database. `--headed` shows the browser; `--slowmo 400` slows it to
watchable speed. The local `.env` multiplies the per-address rate limits, since the suite
signs in hundreds of times a minute from one address.

### Translations

Each language on offer but English has a catalog a translator fills in,
`app/locale/<language>/LC_MESSAGES/django.po`, and its compiled `.mo`. A sentence not yet
translated is shown in English. `docs/TRANSLATING.md` is the translator's guide. After adding
or changing any text on the site, one command brings every catalog up to date, compiles them
and rebuilds DevLang (below); commit what it changes under `app/locale/`:

    python update_translations.py        (in the repository's root; needs GNU gettext: apt install gettext)

### DevLang

On a dev machine there is one language more than in production: **DevLang**, offered to
admins only, in the profile's language list and the header's language picker. Every sentence
in it is the English one with `##` at each end. Anything on a page in DevLang that is *not* between `##` marks is text no translator
could ever be given: a sentence someone forgot to mark for translation, or English stored
somewhere it should not be. `e2e/test_every_page.py` goes through every page in DevLang and
fails on any such words.

DevLang is an ordinary, complete language as far as Django is concerned: a real catalog at
`app/locale/xx/LC_MESSAGES/django.po` (and its compiled `.mo`), holding Argonauth's, allauth's
and Django's sentences. Nothing is made up as pages are served. `update_translations` rebuilds
it.

`tests/test_round_4.py` fails if a template has a sentence the catalog lacks. Words that are
names and not sentences (people, sites, languages, addresses) carry the standard HTML
`translate="no"` in the templates, which the DevLang test skips.

### Firefox

`e2e/test_firefox_flash.py` always runs in Firefox, whatever browser the rest of the run uses
(skipped if Playwright's Firefox is not installed). It guards against the flash of bare text
Firefox shows when stylesheets arrive a moment late: the page's `<body>` is `hidden` until
the last stylesheet un-hides it.

## Layout

| | |
|---|---|
| `app/argonauth/settings.py` | Every behaviour choice. One module for all environments; what differs comes from the environment, and unsafe combinations refuse to start |
| `app/accounts/` | The account: permanent random ID, username, display name, language. `management/commands/prepare.py` is what a container does before it serves |
| `app/oidc/` | The sign-in provider: the endpoints that exist (listed by hand), the claims, app registration |
| `app/links/` | Linked old accounts: the rules, the Link API, the audit log |
| `app/modqueue/` | The moderation queue: items waiting for an admin, what was done to each, the emails to staff |
| `app/jobs.py` | The scheduled jobs: the complete list of what runs on a timer |
| `app/templates/`, `app/static/` | Every page is ours; allauth's are overridden |
| `client/reference_client.py` | A complete app integration in one file |
| `docker/` | The image, the one compose file for every place it runs, the container's start, and a `.env` example for a dev machine and for a server |
| `deploy/` | For a server: the script that starts its `.env`, the one that installs the nginx site and the nightly backup, backup and restore |
| `tests/`, `e2e/` | Unit and flow tests; browser tests |
| `.github/workflows/ci.yml` | Tests and a dependency audit, on every push and weekly |

## Dependencies

`requirements.in` lists the direct runtime dependencies; `requirements.txt` is the locked,
hashed result. After editing a `.in` file:

    pip-compile --generate-hashes --allow-unsafe -o requirements.txt requirements.in
    pip-compile --generate-hashes --allow-unsafe -o requirements-dev.txt requirements-dev.in
