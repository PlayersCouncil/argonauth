# Deploying Argonauth

For the production server (called the droplet below), at `/srv/argonauth`.
Everything runs as root on the droplet unless a step says otherwise.

| File here | What it is |
|---|---|
| `nginx-conf.sh` | Prints the site file for host nginx, filled in from `docker/.env` (template: `nginx/site.conf.template`) |
| `lib.sh` | Shared by the scripts: finds this checkout and reads which instance it is |
| `install-cron.sh` | Installs every scheduled job, and prints what it installed |
| `backup.sh` | Nightly database dump (run by cron, or by hand) |
| `restore.sh` | Puts a dump back |

What has and has not been tried is at the end, under "What Was Tested".

---

## Before The First Start

1. **Memory.** `free -m` on the droplet. Argonauth needs about 200 MB (app about 70,
   database about 100 idle). The compose file caps them at 256 MB and 512 MB.
2. **DNS.** An A record `auth.lotrtcgpc.net` to the prod droplet, and a certificate that
   covers the name.
3. **Mail.** A sender `accounts@lotrtcgpc.net`, and its SMTP host,
   port, user and password. Check the domain has DKIM and DMARC records, not only SPF
   (`dig +short TXT _dmarc.lotrtcgpc.net`, and the mailbox provider's DKIM selector):
   without them, verification mail to Gmail and Outlook is likely to be binned, and no
   verification mail means no accounts.
4. **Discord and Google.** Register an application with each; the callback addresses are in
   `docker/.env.prod.example`. They can be added later: a provider appears on the sign-in
   page once its ID is in `.env`.

## First Start

    cd /srv
    git clone https://github.com/PlayersCouncil/Argonauth.git argonauth
    cd argonauth/docker

    cp .env.prod.example .env
    chmod 600 .env
    nano .env                       # fill in every blank; the file says how to make the secret key

    mkdir -p database static secrets
    chown 10001:10001 static secrets
    chmod 700 secrets

    docker compose build
    docker compose run --rm argonauth python manage.py migrate
    docker compose run --rm argonauth python manage.py createcachetable
    docker compose run --rm argonauth python manage.py generate_signing_key
    docker compose up -d
    docker logs argonauth           # ends with gunicorn "Listening at"

Each of those `run` lines is a step the container refuses to do by itself: it will not
start with unapplied migrations or without a signing key, and its log says which.

**Back up two files now, somewhere that is not this droplet**: `docker/secrets/oidc_signing_key.pem`
and `docker/.env`. They are not in the nightly backup. Losing the key breaks every app's
logins until each is reconfigured; losing `.env` loses the database password.

Then, in order:

    # The words nobody may register as a username (admin, moderator, ...). Gemp names are not reserved
    docker exec argonauth python manage.py import_reserved_names

    # The first admin (asks for a password). Then sign in and switch on two-factor before opening /admin
    docker exec -it argonauth python manage.py create_admin YOURNAME you@example.com

    # Each app that will sign people in (prints its secret once)
    docker exec argonauth python manage.py client save redbook --name "Red Book" --visible tlhh --visible cc --visible gemp:primary --redirect-uri https://redbook.lotrtcgpc.net/login/callback --post-logout-uri https://redbook.lotrtcgpc.net/
    docker exec argonauth python manage.py client save gemp --name "Gemp" --system gemp --visible gemp --redirect-uri https://play.lotrtcgpc.net/gemp-lotr-server/argonauth/callback --post-logout-uri https://play.lotrtcgpc.net/gemp-lotr/ng/login

The Gemp export is `SELECT id, name FROM player` saved as CSV with a header row (DBeaver's
default export works; its leading apostrophes on names starting with `-` are undone).

## nginx

    /srv/argonauth/deploy/nginx-conf.sh              # look at it first; it only prints
    /srv/argonauth/deploy/nginx-conf.sh > /etc/nginx/sites-available/auth.lotrtcgpc.net.conf
    ln -s ../sites-available/auth.lotrtcgpc.net.conf /etc/nginx/sites-enabled/
    nginx -t && systemctl reload nginx

The script fills the template with four things from `docker/.env` and its own location: the
host name (from `ARGONAUTH_SITE_URL`), `ARGONAUTH_PORT`, this checkout's folder, and the
instance name. Run it again after changing any of those, or after a `git pull` that changed
the template.

It uses two nginx snippets the droplet already has: its certificate lines, and `snippets/proxy.conf`.
What it does beyond proxying:

- Serves `/static/` straight from `/srv/argonauth/docker/static/`.
- Limits each visitor's address to 30 requests a minute (with a burst of 15) on the pages
  where passwords and codes are typed, and 10 a second everywhere else. The token, userinfo
  and Link API paths are not limited by address: the apps' own servers call them, and the
  app authenticates and limits those per client.
- Refuses request bodies over 64 KB.

**The app believes `X-Real-IP`.** That is how it tells visitors apart behind nginx, and it
is safe only because nothing but nginx can reach the container (published on `127.0.0.1`).
Do not publish port 1630 on any other address.

Check from outside:

    curl -sI https://auth.lotrtcgpc.net/accounts/login/ | grep -iE "strict-transport|content-security|x-frame|set-cookie"
    curl -s https://auth.lotrtcgpc.net/.well-known/openid-configuration | head -c 300    # issuer must be https://auth.lotrtcgpc.net

## A Second Instance (dev-auth)

Two Argonauths can run side by side on one droplet, for instance `auth.lotrtcgpc.net` and
`dev-auth.lotrtcgpc.net`. Each is **its own checkout with its own `docker/.env`**, and
nothing else: no file in the repository is edited for the second one.

What keeps them apart is one line in `docker/.env`, `ARGONAUTH_INSTANCE`, plus the ports:

| | First | Second |
|---|---|---|
| Checkout | `/srv/argonauth` | `/srv/argonauth_dev` |
| `ARGONAUTH_INSTANCE` | `argonauth` | `argonauth_dev` |
| `ARGONAUTH_PORT` | `1630` | `1640` |
| `ARGONAUTH_DB_PORT` | `3310` | `3311` |
| `ARGONAUTH_SITE_URL` | `https://auth.lotrtcgpc.net` | `https://dev-auth.lotrtcgpc.net` |

Everything that would otherwise collide is named after the instance:

| Thing | Named |
|---|---|
| Compose project, and so its network | `<instance>`, `<instance>_default` |
| Containers | `<instance>`, `<instance>_db` |
| Image | `<instance>:local` (so the two can run different versions of the code) |
| Cron file, logrotate file, cron log | `/etc/cron.d/<instance>`, `/etc/logrotate.d/<instance>`, `/var/log/<instance>-cron.log` |
| Backups | `<checkout>/backups/<instance>-<UTC time>.sql.gz` |
| nginx rate-limit zones | `<instance>_general`, `<instance>_entrance` |
| Browser cookies | The first keeps `sessionid` etc.; a named one uses `<instance>_sessionid` etc. |

Kept apart by being in different folders: the database files, the collected static files, the
signing key (`docker/database`, `static`, `secrets`), and `.env` with its own secrets. **Give
the second instance its own `ARGONAUTH_SECRET_KEY`, database passwords and signing key; do
not copy the first one's.** Its accounts, apps (`client save`) and admins are its own too.

Setting it up is this whole document again from "Before The First Start", in the second
checkout, with the values above: a DNS record for the new name, `nginx-conf.sh` for its site
file, `install-cron.sh` for its jobs if it should have any. Every command in this document
that says `docker exec argonauth ...` is `docker exec argonauth_dev ...` there, and
`docker compose` commands are run from that checkout's `docker` folder.

Three things to decide for a dev instance in particular:

- **Mail.** With real SMTP settings it sends real email, under the same "[Argonauth]" subject
  as the real one. Give it a sender that says dev, or point it at a mail catcher.
- **Discord and Google** each need the dev callback address added to the application (or a
  separate application), or sign-in through them fails there.
- **A test app must never be a client of the production Argonauth.** Links are keyed by the
  app's own IDs (Gemp: `player.id`), and a test server's IDs are production's IDs for
  different people. That is what the dev instance is for.
- **Apps.** An app talks to one Argonauth: a dev Gemp or Red Book that should use dev-auth
  needs its own client registered there (`docker exec argonauth_dev python manage.py client save ...`)
  and dev-auth's address as its issuer.

## Scheduled Jobs

There are three, all run by the droplet's own cron reaching into the containers. Nothing
runs on a timer inside a container. One script installs them and prints exactly what it
installed:

    /srv/argonauth/deploy/install-cron.sh --show     # look first; changes nothing
    sudo /srv/argonauth/deploy/install-cron.sh       # install, or update after a git pull

It writes one file, `/etc/cron.d/argonauth` (named after the instance), and one logrotate file. That cron file is the
complete list of what is scheduled for Argonauth:

| When (UTC) | Job | What it does | If it stops running |
|---|---|---|---|
| 03:30 daily | `deploy/backup.sh` | Dumps the database to `/srv/argonauth/backups`, keeps 30, copies to the DO Space if configured | No new backups. Nothing else breaks |
| 04:10 daily | `manage.py prune_unverified` | Deletes accounts that never verified an email address in 7 days | Unverified sign-ups pile up and squat on usernames |
| 04:20 daily | `manage.py housekeeping` | Deletes expired sessions, expired app tokens, lapsed username holds | Three tables grow slowly; nothing visible for months |

To check they ran, or see why one failed:

    tail -n 30 /var/log/argonauth-cron.log
    ls -lt /srv/argonauth/backups | head -3

Each job prints one line per run starting with its name. To run one now, copy its command
out of `/etc/cron.d/argonauth`. To remove them all: `sudo deploy/install-cron.sh --remove`.

## Backups

`backup.sh` dumps the whole database (accounts, links, the link log, app registrations)
with `mariadb-dump`, compressed, to `/srv/argonauth/backups/argonauth-<UTC time>.sql.gz`,
root-only. It checks the dump is complete before keeping it. A dump holds every email
address and password hash: treat it like the database.

**To the DO Space as well.** Set `ARGONAUTH_BACKUP_S3_URI` in `docker/.env` to a *private*
folder, for example `s3://pc-fileshare/backups/argonauth` (not under anything the CDN
serves), and give root an `s3cmd` configured for the Space:

    apt install s3cmd
    s3cmd --configure        # Access Key and Secret Key: a Spaces key; S3 Endpoint: nyc3.digitaloceanspaces.com (your region);
                             # DNS-style template: %(bucket)s.nyc3.digitaloceanspaces.com
    s3cmd ls s3://pc-fileshare/      # should list the Space

With the address set and no working `s3cmd`, the job fails loudly in the log, after
writing the local dump.

**Rehearsing a restore** (the launch checklist wants this done once). Into a throwaway
database container, touching nothing real:

    docker run -d --name argonauth_restore_test -e MARIADB_ROOT_PASSWORD=scratch mariadb:11.4
    sleep 20
    ARGONAUTH_DB_CONTAINER=argonauth_restore_test /srv/argonauth/deploy/restore.sh "$(ls -1t /srv/argonauth/backups/*.sql.gz | head -1)"
    docker exec argonauth_restore_test mariadb -uroot -pscratch -e "SELECT COUNT(*) FROM argonauth.accounts_user"
    docker rm -f argonauth_restore_test

**A real restore** replaces the database:

    cd /srv/argonauth/docker
    docker compose stop argonauth
    ../deploy/restore.sh /srv/argonauth/backups/argonauth-<time>.sql.gz
    docker compose up -d

## Upgrading

    cd /srv/argonauth
    git pull
    cd docker
    docker compose build
    docker compose run --rm argonauth python manage.py migrate
    docker compose up -d
    sudo ../deploy/install-cron.sh        # only if deploy/ changed; safe to run anyway

Signing in is unavailable for the few seconds the container restarts. People already
signed in to Gemp or Red Book are not affected: apps keep their own sessions.

**Monthly**, to pick up fixes in the base image: `docker compose build --pull --no-cache`
then `docker compose up -d`. The Python base image is pinned by digest in the
`Dockerfile`; moving to a newer one is a one-line change there, made on purpose.

**What to watch**: Django's security announcements, and django-allauth's release notes.
The weekly CI run audits the pinned dependencies and opens an issue when one is flagged.
An allauth upgrade needs the whole test suite run: `app/oidc/` tightens four of its
behaviours and the tests are what notice if an upgrade loosens them again.

## Looking At The Database With DBeaver

The database listens only on the droplet's own `127.0.0.1:3310`, so DBeaver reaches it
through an SSH tunnel: DBeaver logs in to the droplet over SSH and talks to the database
from there. Step by step, in DBeaver on your own machine:

1. **Database → New Database Connection → MariaDB → Next.**
2. On the **Main** tab. These describe the database *as seen from the droplet*:
   - Server Host: `127.0.0.1`
   - Port: `3310`
   - Database: `argonauth`
   - Username: `argonauth`
   - Password: the `MARIADB_PASSWORD` from `/srv/argonauth/docker/.env`
3. On the **SSH** tab, tick **Use SSH Tunnel**. These describe how to reach the droplet:
   - Host/IP: the droplet's address (the one you SSH to)
   - Port: `22`
   - User Name: `root` (or whichever user you log in to the droplet as)
   - Authentication Method: **Public Key**, and Private Key: the same key file your SSH client or
     PuTTY uses for that droplet. If that file ends in `.ppk`, DBeaver wants OpenSSH
     format: in PuTTYgen, load it and use **Conversions → Export OpenSSH key**, and point
     DBeaver at the exported file.
   - Press **Test tunnel configuration**. It should say connected.
4. **Test Connection**, then **Finish**.

If the tunnel test fails, the problem is SSH (address, user, key), not the database. If
the tunnel works and the connection test fails, it is the Main tab (port 3310, password).

The same tunnel from a terminal, for any other tool, is one command; while it runs,
`127.0.0.1:3310` on your own machine is the droplet's database:

    ssh -N -L 3310:127.0.0.1:3310 root@<droplet address>

## Launch Checklist

From `mellon-plan/01`, with where each stands.

- [ ] Discord and Google logins proven with real credentials, including the collision
      case: same email, existing account. It must not sign in on the email alone; it must
      offer the connect page; a wrong password must not connect. (Proven with the stand-in
      provider by the browser tests. Real Discord and Google still to do.)
- [ ] Issuer fixed: the discovery document shows `https://auth.lotrtcgpc.net` everywhere.
- [ ] Security headers verified from outside (the `curl` above; securityheaders.com).
- [ ] Mail reaches Gmail and Outlook inboxes, not spam. DKIM and DMARC in place.
- [ ] Backup restored once onto a scratch container ("Rehearsing a restore").
- [ ] Every admin has read "Removing Someone's Two-Factor" in the main README, and knows the droplet command for when all admins are locked out.
- [ ] Each staff account has a working email address: every new mod queue item is emailed to all of them.
- [ ] Two staff accounts (`create_admin`) with two-factor. No seeded dev accounts exist (`seed_dev` refuses
      to run here; confirm `docker exec argonauth python manage.py shell -c "from accounts.models import User; print(list(User.objects.values_list('username', flat=True)))"`).
- [ ] Privacy page read and agreed (`/privacy/`); it is also what Facebook will ask for.
- [ ] Signing key and `.env` copied off the droplet.
- [ ] `install-cron.sh` run; the next morning, three lines in `/var/log/argonauth-cron.log`.
- [ ] Gemp player names imported. Run the import again when Gemp registration closes.
- [ ] `ARGONAUTH_LINK_URL_GEMP` set in `.env` once Gemp has its link page.

## What Was Tested

Tried, on a Linux machine with Docker 29, nginx 1.24 and MariaDB 11.4 (not the droplet):

- The image builds and the stack runs; all three refusals at start (unwritable folders,
  unapplied migrations, no signing key) stop the container with the right instructions.
- `docker compose run --rm argonauth python manage.py ...` runs a command instead of serving.
- `nginx -t` on the site file with the droplet's two snippets; then, proxying to the
  running app: pages and static files served, each security header present exactly once
  on app pages, static files and nginx's own errors, the entrance limit cutting in after
  the burst, the API paths not limited, a 200 KB body refused.
- `backup.sh`: dump written and verified complete, retention, the failure when the Space
  address is set but `s3cmd` is missing. `restore.sh` into a scratch MariaDB 11.4,
  including the two email-rule indexes; its refusal while the app is running.
- `install-cron.sh`: install, `--show`, `--remove` (writing to a scratch path).
- `prune_unverified` and `housekeeping` through `docker exec`.

Not tried:

- **The copy to the DO Space.** No Space or `s3cmd` was available; that branch of
  `backup.sh` has never run.
- cron actually firing the jobs, and logrotate rotating the log.
- Anything on the droplet itself; real mail; real Discord and Google.
