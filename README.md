# Argonauth

The Player's Council account: one sign-in for Gemp, Red Book, the wiki and the forum.
A small Django + django-allauth site, served at `auth.lotrtcgpc.net`.

- What it is and why: `migration/mellon-plan/` (the specs, kept outside this repo).

**Status: all four build milestones done; not yet deployed.** It signs people in, is a
working sign-in provider for other apps (`mellon-plan/02`: claims, the `links` scope, the
Link API), every page is in the Council's colours with browser tests over every flow, the
hardening in `mellon-plan/01` is in place, and `deploy/` holds the droplet runbook. App
integrators start at [`docs/INTEGRATING.md`](docs/INTEGRATING.md). Still to come: the legacy
verifier for TLHH and CobraCards claims, Facebook, and translations of our own wording.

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

Every page of a local copy has a yellow "Dev Login Only" strip across its top, so that a tab
left open on it is not taken for the real site. A server shows it only when asked to
(`ARGONAUTH_DEV_BANNER=1`, for a test copy such as dev-auth).

The admin is at http://localhost:1630/admin: sign in as `admin` / `argonauth-dev-password`.
Staff must use two-factor authentication, so it then asks for a code. Either add the dev secret
`ARGONAUTHDEVADMINSECRETAAAAAAAAA` to an authenticator app once, or ask for the current code:

    docker exec argonauth python manage.py dev_admin_code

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

No default and no example names a real site. The local example points at the local
ecosystem as it runs on a dev machine (GEMP at http://localhost:17001/gemp-lotr/, RedBook at
http://localhost:1300/, the reference client at http://localhost:1632); the wiki and the
forum have no local address, and a site with no address is simply not offered after sign-in.
The server example holds `example.org` placeholders, each to be replaced. On a server three
values have no default at all: `ARGONAUTH_EMAIL_FROM` (the sender of every email) and
`ARGONAUTH_CONTACT_EMAIL` (the address pages and emails tell people to write to), without
which the app refuses to start, and `ARGONAUTH_NGINX_SSL_SNIPPET` (the droplet's nginx
snippet with its certificate lines), without which `deploy/nginx-conf.sh` writes no site file.

## Tests

Two suites.

**Unit and flow tests** need no browser and no running stack:

    pip install --require-hashes -r requirements-dev.txt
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
watchable speed. The local `.env` multiplies the per-address rate limits (the suite signs
in hundreds of times a minute from one address) and adds a pretend social provider,
"Dummy", which shows a username-and-password page in place of Discord. Any username works
and the password is not checked; the username `frodo` arrives as `frodo@example.com`, which
is how to see the "you already have an account" page.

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
| `app/accounts/` | The account: permanent random ID, username, display name, language |
| `app/oidc/` | The sign-in provider: the endpoints that exist (listed by hand), the claims, client registration |
| `app/links/` | Linked old accounts: the rules, the Link API, the audit log |
| `app/modqueue/` | The moderation queue: items waiting for an admin, what was done to each, the emails to staff. `accounts/username_requests.py` is its one kind of item so far |
| `client/reference_client.py` | A complete app integration in one file |
| `app/templates/`, `app/static/` | Every page is ours; allauth's are overridden |
| `docker/docker-compose.yml` | `argonauth` + `argonauth_db` (+ Mailpit locally), published on 127.0.0.1 only. Project, containers, image and network are named after `ARGONAUTH_INSTANCE` in `docker/.env`, so a second Argonauth can run beside this one: `deploy/README.md`, "A Second Instance" |
| `docker/.env.*.example` | The settings for each place it runs |
| `docker/entrypoint.sh` | Container start |
| `docker/Dockerfile` | The image. Built from the repo root (the build needs `app/` and `requirements.txt`), so its paths start there and `.dockerignore` stays at the root |
| `tests/` | Unit and flow tests |
| `e2e/` | Browser tests |
| `deploy/` | The droplet: nginx site file, cron installer, backup and restore, the runbook |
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

## Admin Tasks

All of these are also reachable from the droplet as `docker exec argonauth python manage.py ...`.

| Task | How |
|---|---|
| Find a person, disable an account | Admin, Users. Unticking "Active" stops every future sign-in everywhere |
| Link an old account on an admin's say-so | Admin, Links, Add. Recorded with proof "admin" and the admin's name |
| Unlink | Admin, Links, open the link, Delete. A reason is required and recorded. Tell the app's admins too: the app keeps its own note |
| See who tried to claim what | Admin, Link events. Filter outcome "conflict" for accounts two people have claimed |
| Answer a username change request | **Mod Queue** (top bar, for staff; `/moderation/`). Approve makes the change and emails the person; Decline emails them your note. Every new item is emailed to all staff. Addressed items stay under "Addressed" |
| Remove someone's lost two-factor | Admin, Users, the person, **Remove Two-Factor** (shown while they have it on). A reason is required. It signs nobody out: if someone else may be signed in as them, untick Active, save, then tick it again and save. See "Removing Someone's Two-Factor" below |
| Help someone whose mailbox is gone | Admin, Users, the person, **Replace Email Address**. The address typed becomes the account's one address, verified, on the admin's word; the others are removed. Refused if another account has verified it. Both the old and the new address are told. They are signed out everywhere (every session and app token; recognised browsers are forgotten) |
| Remove a hijacked or unwanted provider login | Admin, Users, the person, **Remove Connected Login**. Refused if it is the person's only way in: give them a password first. They are signed out everywhere, so whoever used the login is out too |
| Rename someone | Admin, Users, the person, **Change Username** (the username on the form is read-only). The old name is held, exactly as after an approved request |
| Delete an account | Only one with no links: unlink first (Links, Delete, with a reason). It ends the account's sessions and app tokens, removes its mod-queue items, and is noted in the erasure list for restores. `erase_account` is the usual way to remove a person |
| Release a held old username | Admin, Reserved Names, the name, **Release This Name**, with a reason; recorded on the account it was held for |
| Reserve a word as a username | Add it to `RESERVED_USERNAMES` in settings, then `manage.py import_reserved_names`. Gemp player names are not reserved |
| Remove someone's data on request | `manage.py erase_account <ID, username or email>`. Keeps a disabled shell with the ID and links |
| Clear out never-verified sign-ups | `manage.py prune_unverified` (daily, by cron: `deploy/README.md`) |
| Make another admin | `manage.py create_admin <username> <email>` (run with `docker exec -it`; it asks for a password) |
| Register or change an app | `manage.py client ...`, below |

Staff accounts cannot open the admin or the mod queue until they have switched on two-factor
sign-in, and each browser is asked for a code before its first staff page (a browser that
was signed in before two-factor was switched on is asked once, then carries on).

**Whatever an admin does to an account is recorded on that account.** Every change made
from the admin writes a line in the account's log with the admin's name: a save of the
user form (which fields, from what to what), a password set or switched off, a link added
or removed, and the four buttons (**Remove Two-Factor**, **Replace Email Address**,
**Remove Connected Login**, **Change Username**), each of which asks for a reason, records
it, and emails the person. Those lines are kept for good; the rest of the log is pruned
after `ARGONAUTH_ACCOUNT_LOG_DAYS` (two years).

**What the admin cannot do.** The rows of email addresses, connected logins and sessions
can be looked at and not edited: an admin cannot mark an arbitrary address verified, attach
a Discord or Google login to someone, or see or replace anyone's authenticator from a web
form. Those were silent ways into any account. The account's "Email address" field is a
read-only copy of the primary address. To help someone whose verification mail never
arrives, check the mail log first; if the mailbox is gone, use Replace Email Address.
Holds on old usernames can be looked at, not edited. An admin's own password is changed on
the site's Change Password page (the admin's own link goes there), and password sign-in
cannot be switched off for an account that has no connected login.

The admin is Django's own, wearing the site's header, footer and colours
(`app/templates/admin/base_site.html`, `app/static/argonauth-admin.css`). The link that reads
"Admin Dashboard" on the site reads "Main Site" in the admin, in the same place.

Disabling an account (unticking "Active") also ends every session it has, so enabling it
again later does not let an old browser straight back in.

### Removing Someone's Two-Factor

Someone who has lost both their authenticator and their recovery codes cannot get back in
alone: there is no emailed reset (Ketura, 2026-11-22). An admin removes it for them. Before
doing so:

1. Open the person's **Account Log** (button on their page in the admin). A recent
   `password_accepted` with no `signed_in` after it means they know the password and are stuck
   at the second step.
2. Write to the account's verified email address and wait for a reply from that address. A
   connected Discord or Google login that you can reach them on is extra evidence.
3. For a staff account, another admin confirms by voice or from a known Discord account.
   Never on email alone.

Then **Remove Two-Factor**, with a reason saying what you checked. The authenticator and any
remaining recovery codes are deleted, the person is emailed, and it is recorded in the account
log and the admin's history with your name and the reason. They sign in with the password alone
and set two-factor up again.

If every admin is locked out, the way back is on the droplet:

    docker exec -it argonauth python manage.py remove_two_factor <username or email> --reason "..."

It shows the account it found and asks you to type the username before it does anything.
The name or address must be spelled as the account has it (upper and lower case aside):
`frodó` is not `frodo`.

## Deploying

[`deploy/README.md`](deploy/README.md) is the runbook for the droplet: first start, nginx,
the scheduled jobs and the script that installs them, backups and restoring, upgrading,
reaching the database with DBeaver over SSH, the launch checklist, and a plain list of what
was and was not tested.

Two things worth knowing before reading it. Locally, database migrations are applied at
container start (`ARGONAUTH_AUTO_MIGRATE=1` in `.env.local.example`) and the signing key is
made by itself; on the droplet neither happens silently. The container refuses to start
with unapplied migrations or without a key, and its log gives the command to run.
