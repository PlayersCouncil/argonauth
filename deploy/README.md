# Deploying Argonauth

Five steps on a new server, two for every upgrade after it. Once it is running,
[`docs/OPERATIONS.md`](../docs/OPERATIONS.md) covers backups, restoring, changing keys and
the admin's tasks.

## What The Server Needs First

- **Docker** with Compose, and **nginx** laid out as Debian and Ubuntu lay it out
  (`/etc/nginx/sites-available`, `sites-enabled`, `snippets`). The site runs in containers
  published on `127.0.0.1` only; the server's own nginx puts it on the web.
- **A name and a certificate.** A DNS record for the site's name pointing at the server,
  and an nginx snippet holding the server's `listen 443 ssl` and certificate lines for it.
  Also `snippets/proxy.conf`, the usual proxy headers; it must pass on `Host`,
  `X-Real-IP` and `X-Forwarded-Proto`.
- **A mail account** the site can send from: its SMTP host, port, user and password. The
  server must offer TLS (STARTTLS on port 587, or TLS outright on 465): mail is never sent
  to a server in the clear. Check
  that the sending domain has DKIM and DMARC records, not only SPF. Without them,
  verification mail to Gmail and Outlook is likely to be binned, and no verification mail
  means no accounts.
- **Memory.** About 250 MB idle. Each password check takes another 100 MB for a fraction
  of a second, up to four at once, so allow 550 MB at the site's busiest.

## First Deployment

**1. Get the code.**

    git clone https://github.com/PlayersCouncil/Argonauth.git /srv/argonauth

**2. Make `docker/.env` and fill it in.** The script copies the example and fills in every
secret the installation makes up for itself. The file is then worked through from the
top: sections 1 and 2 (the site's address, its first admin, outgoing mail) are required,
section 3 is one block to uncomment for each app that signs people in here, and section 5
names the certificate snippet. Every line says above it what it needs.

    /srv/argonauth/deploy/new-env.sh
    nano /srv/argonauth/docker/.env

**3. Start it.** This builds the image, makes the data folders, migrates the database,
makes the signing key, registers the apps `.env` declares and makes the first admin.

    cd /srv/argonauth/docker
    docker compose up -d --build

**4. Put it on the web and schedule the backup.** One script, for the two things that
live on the server and not in the containers. It checks the nginx site file before nginx
uses it, and takes it out again if nginx does not accept it.

    sudo /srv/argonauth/deploy/install.sh

**5. Choose the admin's password, and copy the secrets off the machine.** The container's
log has the address at which the first admin chooses a password. Do it now: until the
address is used it is as good as the admin's password, so the log is not something to
paste anywhere. Then sign in and switch on Two-Factor Authentication, which the admin
pages require.

    docker logs argonauth

Then copy `docker/.env` and the `docker/secrets/` folder somewhere that is not this
server. They are in no backup. Without them the database and its dumps cannot be read,
and every app's sign-in breaks.

To check it from outside:

    curl -s https://auth.example.org/.well-known/openid-configuration | head -c 300    # "issuer" must be the site's https address

Each app's own settings take three things from here: the site's address, and the two
secrets in the app's block of `docker/.env` (for RedBook, `SSO_CLIENT_SECRET` and
`SSO_NOTIFY_SECRET`).

### If A Start Fails

`docker logs argonauth` ends with the reason. A setting in `docker/.env` that is missing
or unsafe is named, as is an app or a first admin that could not be made. Correct the
file and run `docker compose up -d` again: every step of a start can be run any number of
times, so one that stopped part-way is simply finished by the next.

## Upgrading

    cd /srv/argonauth
    git pull
    cd /srv/argonauth/docker
    docker compose up -d --build
    sudo /srv/argonauth/deploy/install.sh        # only needed when deploy/ changed; safe to run anyway

Database migrations are applied as the container starts. Signing in is unavailable for
the few seconds the container restarts; people already signed in to GEMP or RedBook are
not affected, since apps keep their own sessions. To go back to the code from before an
upgrade that changed the database, restore the dump made before it
(`docs/OPERATIONS.md`, "Restoring") rather than migrating backwards.

**Monthly**, to pick up fixes in the base images: `docker compose build --pull --no-cache`,
then `docker compose up -d`. The Python and MariaDB images are pinned by digest
(`docker/Dockerfile`, `docker/docker-compose.yml`); moving to a newer one is a one-line
change there, made on purpose.

**What to watch**: Django's security announcements, and django-allauth's release notes.
The weekly CI run audits the pinned dependencies and opens an issue when one is flagged.
An allauth upgrade needs the whole test suite run: `app/oidc/` tightens four of its
behaviours and the tests are what notice if an upgrade loosens them again.

## Changing A Setting

Edit `docker/.env`, then:

    cd /srv/argonauth/docker
    docker compose up -d

A line in sections 5 and 6 of the file (the web server, backups) is read by the scripts on
the server instead: after changing one, `sudo /srv/argonauth/deploy/install.sh`.

## A Second Instance

Two Argonauths can run side by side on one server, for instance a live site and a test
copy of it. Each is **its own checkout with its own `docker/.env`**, set up by the five
steps above; no file in the repository is edited for the second one. Four lines of its
`.env` must differ from the first's:

| | First | Second |
|---|---|---|
| Checkout | `/srv/argonauth` | `/srv/argonauth_dev` |
| `ARGONAUTH_INSTANCE` | `argonauth` | `argonauth_dev` |
| `ARGONAUTH_PORT` | `1630` | `1640` |
| `ARGONAUTH_DB_PORT` | `3310` | `3311` |
| `ARGONAUTH_SITE_URL` | `https://auth.example.org` | `https://dev-auth.example.org` |

Everything that would otherwise collide is named after the instance or the site's name:
the compose project and its network, the containers (`<instance>`, `<instance>_db`,
`<instance>_jobs`), the image, the nginx site file and its rate-limit zones, the cron and
logrotate files, the backups, and the browser cookies. `new-env.sh` gives each instance
secrets of its own; never copy one instance's keys to another.

For a test copy in particular:

- **Say that it is one.** `ARGONAUTH_DEV_BANNER=1` puts a yellow "Dev Login Only. This is
  not for production use." strip across the top of every page. Without it a test copy
  looks exactly like the real site.
- **Mail.** With real SMTP settings it sends real email. Give it a sender that says so, or
  point it at a mail catcher.
- **Discord and Google** need an application of their own for the test copy, with its
  callback address. Never the live site's application.
- **Apps.** An app talks to one Argonauth. A test GEMP or RedBook is declared in the test
  copy's `.env` (with `ARGONAUTH_CLIENT_<SITE>_ID` if it goes by another ID, such as
  `redbook-dev`), and is never made a client of the live site: links are keyed by the
  app's own IDs, and a test server's IDs are the live one's IDs for different people.
- **Never give it a live site's `ARGONAUTH_NOTIFY_URL_*`**: it would rename and sign out
  real people there.

## What install.sh Puts On The Server

`sudo deploy/install.sh --show` prints all of it without changing anything, and
`sudo deploy/install.sh --remove` takes it out again.

| File | What |
|---|---|
| `/etc/nginx/sites-available/<site's name>.conf`, linked from `sites-enabled` | The site file, written from `deploy/nginx/site.conf.template` and the values in `docker/.env` |
| `/etc/cron.d/<instance>` | One job: `deploy/backup.sh`, nightly |
| `/etc/logrotate.d/<instance>` | Keeps a year of `/var/log/<instance>-cron.log` |
| `docker/secrets/backup-passphrase` | What the dumps are encrypted with. Made once, never replaced |

What the site file does beyond proxying is explained in the template's own comments. In
short: it serves `/static/` straight from `docker/static/`; it limits each visitor's
address (more tightly on the pages where passwords and codes are typed), with the apps'
own calls counted apart so that a burst of look-ups never refuses a sign-in; and it keeps
password-reset and confirmation links, which are secrets until used, out of nginx's logs.

**The app believes `X-Real-IP`.** That is how it tells visitors apart behind nginx, and it
is safe only because nothing but nginx can reach the container. Do not publish
`ARGONAUTH_PORT` on any address but `127.0.0.1`.
