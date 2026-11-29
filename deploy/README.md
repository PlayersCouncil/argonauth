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

1. **Memory.** `free -m` on the droplet. Idle, Argonauth uses about 250 MB (app 100 to
   150, database about 100). Each password check takes another 100 MB for a fraction of a
   second, up to four at once, so the droplet needs about 550 MB free for the app at its
   own busy moments. The compose file caps the containers at 1 GB and 512 MB; a cap
   reserves nothing.
2. **DNS.** An A record `auth.lotrtcgpc.net` to the prod droplet, and a certificate that
   covers the name.
3. **Mail.** A sender `accounts@lotrtcgpc.net`, and its SMTP host,
   port, user and password. The sender goes in `ARGONAUTH_EMAIL_FROM`, and the address
   people are told to write to in `ARGONAUTH_CONTACT_EMAIL`: both are required. Check the domain has DKIM and DMARC records, not only SPF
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
    nano .env                       # fill in what the file asks for; it says how to make the keys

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

Some lines in `.env` stay empty on a working server: the two `_OLD` keys (filled only while
a key is being changed), `ARGONAUTH_MFA_ACCEPT_PLAINTEXT` (refused on a server), the
`ARGONAUTH_LINK_URL_*` addresses until each app has its link page, the
`ARGONAUTH_NOTIFY_*` pairs until each app can be told of account changes ("Telling The Other Sites"), and
`ARGONAUTH_BACKUP_S3_URI` unless dumps are also copied to a Space.

**Back up two files now, somewhere that is not this droplet**: `docker/secrets/oidc_signing_key.pem`
and `docker/.env`. They are not in the nightly backup. Losing the key breaks every app's
logins until each is reconfigured; losing `.env` loses the database password and
`ARGONAUTH_MFA_KEY`, without which nobody's two-factor sign-in can be read. The backup
passphrase joins them later ("Backups"). Together these are **the off-droplet bundle**; what
it opens, and what to do if it leaks, is under "Changing The Secret Keys".

Then, in order:

    # The words nobody may register as a username (admin, moderator, ...). Gemp names are not reserved
    docker exec argonauth python manage.py import_reserved_names

    # The first admin (asks for a password). Then sign in and switch on two-factor before opening /admin
    docker exec -it argonauth python manage.py create_admin YOURNAME you@example.com

    # Each app that will sign people in (prints its secret once)
    docker exec argonauth python manage.py client save redbook --name "RedBook" --visible tlhh --visible cc --visible gemp:primary --redirect-uri https://redbook.lotrtcgpc.net/login/callback --post-logout-uri https://redbook.lotrtcgpc.net/
    docker exec argonauth python manage.py client save gemp --name "GEMP" --system gemp --visible gemp --redirect-uri https://play.lotrtcgpc.net/gemp-lotr-server/argonauth/callback --post-logout-uri https://play.lotrtcgpc.net/gemp-lotr/ng/login

The Gemp export is `SELECT id, name FROM player` saved as CSV with a header row (DBeaver's
default export works; its leading apostrophes on names starting with `-` are undone).

## nginx

    /srv/argonauth/deploy/nginx-conf.sh              # look at it first; it only prints
    /srv/argonauth/deploy/nginx-conf.sh > /etc/nginx/sites-available/auth.lotrtcgpc.net.conf
    ln -s ../sites-available/auth.lotrtcgpc.net.conf /etc/nginx/sites-enabled/
    nginx -t && systemctl reload nginx

The script fills the template from `docker/.env` and its own location: the host name (from
`ARGONAUTH_SITE_URL`), `ARGONAUTH_PORT`, this checkout's folder, the instance name, the
limits (`ARGONAUTH_NGINX_*`), and the snippet with the droplet's certificate lines,
`ARGONAUTH_NGINX_SSL_SNIPPET`, which has no default. For example:

    ARGONAUTH_NGINX_SSL_SNIPPET=snippets/ssl-example.org.conf

Without that line the script writes nothing and says what to set. Run it again after
changing any of those, or after a `git pull` that changed the template. The site file also
includes the droplet's existing `snippets/proxy.conf`. What it does beyond proxying:

- Serves `/static/` straight from `/srv/argonauth/docker/static/`.
- Limits each visitor's address to 30 requests a minute (with a burst of 15) on the pages
  where passwords and codes are typed, and 10 a second everywhere else. The waiting page's
  question "has my address been confirmed yet?" (`/accounts/confirm-email/status/`) has a
  pool of its own, 5 a second with a burst of 30, so that people waiting for their mail
  behind one address are never refused Sign In for their own polling. The paths the apps'
  own servers call have two pools of their own, so that a burst of look-ups cannot refuse
  sign-ins: the token and userinfo paths (10 a second per address, burst 50) and the Link
  API (20 a second, burst 400). The four numbers are `ARGONAUTH_NGINX_*` in `docker/.env`;
  after changing one, run `nginx-conf.sh` again and reload nginx. (The app itself counts
  wrong app secrets, per app and per address, and lets at most
  `ARGONAUTH_SECRET_HASHING_SLOTS` of its four threads (two unless set) check app secrets
  at once, so that a flood of new addresses each sending a secret cannot hold up every
  other page. A check that finds every slot busy is answered "try again in a second"
  (429 with `Retry-After: 1`), which an app retries; a secret already found right is never
  made to wait. If GEMP's or RedBook's logs show such 429s at ordinary times, raise it to 3.)
- Counts an IPv6 visitor by their /64, as the app does.
- Allows one address 20 connections at once, and gives a request 10 seconds to send its
  headers and each part of its body. Without this one address trickling request bodies
  could hold every connection nginx has, for the other sites on the droplet too.
- Keeps password-reset and email-verification links out of the access log: each is a
  secret until used. Those requests are logged as "(a secret link)", however the address is
  written (percent-encoded, in capitals, with doubled slashes): nginx picks the location from
  the decoded address, and that location comes first in the file. An app's sign-out address,
  whose query carries the person's ID token, is logged as "/identity/o/logout (query not
  logged)". A secret link carried in another address's query (`?next=`) is logged the
  same way, and so is a request nginx refuses before it reads the address properly (a
  request line too long, a cookie over 8 KB). A Referer naming a secret link is written as
  "(a secret link)", and browsers are told (`Referrer-Policy: strict-origin`) to send only
  this site's name as the Referer in the first place. (The app's own log,
  `docker logs argonauth`, blanks the same parts.)
- Keeps them out of the **error log** as well. nginx writes the whole request line there when
  a limit refuses a request or the app does not answer (every restart, so every upgrade).
  The locations that carry a secret write only critical lines (`error_log ... crit`), and
  the access log still shows such a request's 429, 502 or 504. What configuration cannot
  keep out: a critical or alert line about one of those requests itself (nginx out of
  memory or of open files, and the gzip alert below), and, from a browser that ignores
  `Referrer-Policy`, the Referer that nginx adds to the error line of an ordinary page
  reached from a secret one. So treat `/var/log/nginx/error.log` as holding secrets: it is
  readable by root and the `adm` group only, and is kept 14 days. With a zlib other than
  Ubuntu's own (zlib-ng, for one), nginx writes an alert with the request line for every
  gzipped answer: check `ldd "$(command -v nginx)" | grep libz` names
  `/lib/x86_64-linux-gnu/libz.so.1`.
- **The log files named in the generated file are `/var/log/nginx/access.log` and
  `/var/log/nginx/error.log`: change them there if the droplet logs elsewhere.**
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
| nginx rate-limit zones | `<instance>_general`, `<instance>_entrance`, `<instance>_token`, `<instance>_link_api` |
| Browser cookies | The first uses `__Host-sessionid`, `__Host-csrftoken` and the like; a named one puts its name after the prefix, `__Host-<instance>_sessionid` and so on (without `__Host-` on a dev machine over plain http) |

Kept apart by being in different folders: the database files, the collected static files, the
signing key (`docker/database`, `static`, `secrets`), and `.env` with its own secrets. **Give
the second instance its own `ARGONAUTH_SECRET_KEY`, `ARGONAUTH_MFA_KEY`, database passwords,
`ARGONAUTH_NOTIFY_SECRET_<SITE>` secrets and signing key; do not copy the first one's.**
Both databases are called `argonauth`, each in its own container: `restore.sh` tells their
dumps apart by the site each names in its first line, and refuses the other instance's. Its accounts, apps (`client save`) and admins are its own too.

Setting it up is this whole document again from "Before The First Start", in the second
checkout, with the values above: a DNS record for the new name, `nginx-conf.sh` for its site
file, `install-cron.sh` for its jobs if it should have any. Every command in this document
that says `docker exec argonauth ...` is `docker exec argonauth_dev ...` there, and
`docker compose` commands are run from that checkout's `docker` folder.

Five things to decide for a dev instance in particular:

- **Say that it is one.** `ARGONAUTH_DEV_BANNER=1` in its `docker/.env` puts a yellow "Dev
  Login Only. This is not for production use." strip across the top of every page, the
  admin and the error pages included. Without it a dev instance looks exactly like the
  real site. After changing it: `docker compose up -d`.
- **Mail.** With real SMTP settings it sends real email, under the same "[PC Account]" subject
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

There are four, all run by the droplet's own cron reaching into the containers. Nothing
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
| 04:20 daily | `manage.py housekeeping` | Deletes expired sessions, app tokens, rate-limit rows, cache rows and username holds; recognised browsers unused for a year; Link API look-ups and failed calls older than 90 days (links made, refused or removed are kept for good); account-log lines older than `ARGONAUTH_ACCOUNT_LOG_DAYS` (two years), except those recording what an admin did to the account, which stay as long as the account; and what the other sites were told, 30 days after they were told | Those tables grow; nothing visible for months. (The cache also clears out its own expired rows as it is written to, so it stays small even then) |
| Every 5 minutes | `manage.py send_notices` | Tells the other sites (GEMP, RedBook) of account changes they could not be told of when they happened: a site that was down is tried again here | A site that was unreachable at the moment of a change is not told of it: it keeps a switched-off account's session, or an old name, until that person next signs in there. Calls that get through first time are unaffected |

To check they ran, or see why one failed:

    tail -n 30 /var/log/argonauth-cron.log
    ls -lt /srv/argonauth/backups | head -3

Each job prints one line per run starting with its name. To run one now, copy its command
out of `/etc/cron.d/argonauth`. To remove them all: `sudo deploy/install-cron.sh --remove`.

## Telling The Other Sites

GEMP and RedBook keep their own sessions, for months, and a copy of each person's name.
This site calls them when an account is renamed, switched off or on again, erased, signed
out of everything, given a new password or has its links changed, so that a banned account
stops working there at once and not at its next sign-in. What is sent is in
`docs/INTEGRATING.md`, "What This Site Tells You".

A site is told only about accounts it knows: those that have signed in to one of its
clients, or have been linked to an account in the system one of its clients speaks for
(an admin's GEMP link makes GEMP know the account). Never about an account with no
confirmed address. So each client must say which site it is:

    docker exec argonauth python manage.py client list                  # "site" on each
    docker exec argonauth python manage.py client save gemp --name GEMP --redirect-uri <as listed> --site gemp

A client named after its site (`gemp`, `gemp-dev`, `redbook`) is given it when it is made
or when this version is first started; any other client (the reference client) is no site
until given one. `--site none` takes it away. Sign-ins to a client before it had its site
do not count: those people count from their next sign-in there.

A site is called once `docker/.env` has both lines for it, the address of its receiving
API and the secret the two sites share:

    ARGONAUTH_NOTIFY_URL_REDBOOK=https://<RedBook>/api/argonauth/v1
    ARGONAUTH_NOTIFY_SECRET_REDBOOK=<openssl rand -hex 32; the same value as RedBook's SSO_NOTIFY_SECRET>

then `docker compose up -d`. The container refuses to start with one line of a pair and
not the other, with an address that is not https, that has a name and password before the
host or a `?` or `#` part, or with a secret under 32 characters. The secret must not be the
site's client secret. A test copy of this site must never be given a live site's address:
it would rename and sign out real people there.

A call is made the moment the change is saved, by one sender in the web process; a change
made by a `manage.py` command is sent before the command ends. One that does not get
through is tried again by the `send_notices` job for a week ("Scheduled Jobs"). Only one
sender runs at a time, so cron runs never pile up: a run that finds another at work says
"another sender is at work" and leaves it to that one. Each call takes at most ten seconds,
each site is called on its own (a site that hangs delays no other), and a site that does
not answer at all is not called again until the next run.

`end_all_sessions` also tells each site `signed-out` about every account it knows, and
waits for those calls before it ends (one at a time to each site; many accounts take a
while).

To check a site is being told, change your own language on the Profile page and back (your
account must have signed in to that site), then:

    docker exec argonauth python manage.py shell -c "from accounts.models import AppNotice; [print(n.made, n, n.attempts, n.done, n.outcome) for n in AppNotice.objects.order_by('-pk')[:10]]"

Each line is one call: `200` in the last column is a site that took it. What else can be there:

| Last column | Meaning | What to do |
|---|---|---|
| `401: refused` (and a mail to the admins) | The secret here is not the one the site has | Make the two the same; the call is not sent again |
| `404: ... does not take this call` on a `password`, `signed-out` or `links` line | The site has not built that call | Nothing: those three are optional |
| `404: ...` on an `account`, `disabled` or `erased` line | The address is wrong, or the site has no receiver | Correct `ARGONAUTH_NOTIFY_URL_<SITE>` |
| `3xx: a redirect, not followed` (and a mail to the admins) | The site's address has moved | Correct `ARGONAUTH_NOTIFY_URL_<SITE>`; the call is not sent again |
| `TimeoutError`, `ConnectionRefusedError`, another error's name, or `5xx`, with no time before it | The site did not answer; it is being tried again | Nothing, unless it lasts |
| `moot: ...` | A newer call said the same, or the account was erased | Nothing |
| `switched on again ...` / `switched off ...` | Not sent: no longer true when its turn came (the account's next call says what is) | Nothing |
| `given up: ...` (and a mail to the admins) | A week of trying failed | The site learns at that person's next sign-in. To end a session there sooner, use the site's own admin tools |

## Backups

`backup.sh` dumps the database (accounts, links, the link log, app registrations) with
`mariadb-dump`, compressed, to `/srv/argonauth/backups/argonauth-<UTC time>.sql.gz`,
root-only. It checks the dump is complete before keeping it. A dump holds every email
address and password hash: treat it like the database.

**What is not in a dump.** Signed-in sessions, app tokens, rate-limit counters and the
cache: their tables are dumped empty. A dump is therefore not a bundle of live sessions,
and restoring one signs everybody out. Authenticator secrets and recovery codes are in
it, encrypted with `ARGONAUTH_MFA_KEY`, which is in `docker/.env` and not in the dump:
keep the two apart.

**Encrypt them.** Make a passphrase file once, and name it in `docker/.env`:

    umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(48))" > /root/argonauth-backup-passphrase
    # docker/.env:  ARGONAUTH_BACKUP_PASSPHRASE_FILE=/root/argonauth-backup-passphrase

Dumps are then written as `...sql.gz.gpg` (gpg, AES-256). **Copy the passphrase off the
droplet, with the signing key and `.env`:** without it the dumps cannot be read by
anyone, you included.

**To a DO Space as well.** Only encrypted dumps are copied: with a Space address set and
no passphrase file, the job stops and says so. Use a Space of its own for backups, with
an access key limited to it. Not the shared file bucket: the CDN in front of that bucket
serves anything in it whose own setting is public, the file names are predictable, and
nothing but that one per-file setting would stand between a dump and the world. Then:

    apt install s3cmd
    s3cmd --configure        # Access Key and Secret Key: the key for the backup Space; S3 Endpoint: nyc3.digitaloceanspaces.com (your region);
                             # DNS-style template: %(bucket)s.nyc3.digitaloceanspaces.com
    s3cmd ls s3://<backup space>/      # should list the Space
    # docker/.env:  ARGONAUTH_BACKUP_S3_URI=s3://<backup space>/argonauth

The script uploads each dump private, then reads the object's access list back and fails
loudly if it is public. After the first night, check once by hand that the world cannot
fetch one. This must answer 403:

    curl -sI https://<backup space>.nyc3.digitaloceanspaces.com/argonauth/$(ls -1t /srv/argonauth/backups | head -1) | head -1

With the address set and no working `s3cmd`, the job fails loudly in the log, after
writing the local dump. `ARGONAUTH_BACKUP_KEEP` must be 1 or more; anything else stops
the job before it deletes anything (`0` and `00` included).

**Rehearsing a restore** (the launch checklist wants this done once). Into a throwaway
database container, touching nothing real:

    docker run -d --name argonauth_restore_test -e MARIADB_ROOT_PASSWORD=scratch mariadb:11.4
    sleep 20
    ARGONAUTH_DB_CONTAINER=argonauth_restore_test /srv/argonauth/deploy/restore.sh "$(ls -1t /srv/argonauth/backups/*.sql.gz* | head -1)"
    # it says it was a rehearsal, and prints none of the steps that follow a real restore
    docker exec argonauth_restore_test mariadb -uroot -pscratch -e "SELECT COUNT(*) FROM argonauth.accounts_user"
    docker rm -f argonauth_restore_test

## Restoring

A restore replaces the database: it is dropped and made again from the dump, so that it
then holds exactly what the dump holds, whatever the code has added since.

    cd /srv/argonauth/docker
    docker compose stop argonauth
    ../deploy/restore.sh /srv/argonauth/backups/argonauth-<time>.sql.gz
    docker compose run --rm argonauth python manage.py migrate     # always; see below
    # the erasures it lists, and the second-factor key if it changed (below), then:
    docker compose up -d

**Migrations.** A dump made before an upgrade (the usual one to reach for when an upgrade
goes wrong, with the code left as it is now) lacks the tables and columns the upgrade
added. `migrate` adds them, as after any upgrade; on a dump as new as the code it does
nothing. Until it has run the container will not start ("unapplied migrations"), and the
erasure commands below need it too, so it comes first. To go back to the older code as
well, check out that code first, build, and restore then; `migrate` has nothing to do.

The script first decrypts the dump (with `ARGONAUTH_BACKUP_PASSPHRASE_FILE`) into a
root-only file beside the backups and checks it: that gpg succeeded, that it is a whole
gzip file, and that it ends as a complete dump does. If any of that fails (a wrong
passphrase, a dump cut short, the wrong file) it says what, says that nothing was changed,
and exits with an error; the database and everyone's sessions are as they were. The same if
the dump is of another database (another `MARIADB_DATABASE`) or of another site: `backup.sh`
writes the site's address (`ARGONAUTH_SITE_URL`) and the time into each dump's first line,
and `restore.sh` refuses a dump that names another site, such as the dev instance's, whose
database is also called `argonauth`. A dump from before that line existed is accepted only
under this instance's own file name (`argonauth-<time>.sql.gz`), with a warning. If the
database itself then refuses the dump part-way, it says so: the database may then be empty
or hold part of the dump, so fix what the message says and run the restore again before
starting the app.

**It undoes everything since the dump, and nobody is told.** `restore.sh` says so and asks
for the word `restore` before it starts. What comes back:

- **Erased accounts**, with their names, addresses and sign-in methods. The privacy page
  promises an erasure; a restore takes it back. Each erasure is also noted, by account ID
  and time only, in `docker/secrets/erasures.log`, outside the database. After loading the
  dump, `restore.sh` lists the erasures made since it, each with the command that makes it
  again, for example:

      cd /srv/argonauth/docker
      docker compose run --rm argonauth python manage.py erase_account --id 3f2a9c1b-... --yes

  Run them before starting the app (`docker compose run` works with the app stopped), so
  that nobody can sign in to an erased account in between. If the dump's
  file name has been changed, the script cannot tell its date and lists every erasure on
  record; an account that the dump already had erased, or that the dump does not have at
  all, is refused by that command with a message, and nothing changes.
- **Old passwords.** A password changed or reset since the dump works again, including
  one changed because it was stolen. Tell everyone who changed a password in that window
  (the account log of the live site, if it can still be read, has `password_changed` and
  `password_reset` lines) to change it again.
- **Removed second factors and connected logins**, and email addresses removed since.
  Redo any removal made because a device or a login was lost or stolen.
- **Gone:** accounts made since the dump, and links made since (to GEMP and the other
  apps). Those people register or link again.
- **Sign-ups that were pruned** as never confirmed come back as they were, and cannot sign
  in; the next night's `prune_unverified` removes them again. (They are not in the erasure
  list: nothing personal was promised gone.)

**The other sites were told of what the restore undid.** GEMP and RedBook were called when
an account was renamed, switched off, erased or signed out since the dump ("Telling The
Other Sites"), and kept what they were told: a name changed back here stays changed there,
a ban lifted by the restore stays a ban there. So once the app is up again
(`docker compose up -d`), run

    docker exec argonauth python manage.py send_notices --tell-again

It tells each site again, from the restored database, about every account that site knows:
its claims and links as they now are, or, for one that is switched off, that it is switched
off and signed out. A site learns nothing new about accounts it first met after the dump was
made: to the restored database they have never signed in there, and they count again from
their next sign-in.

Everybody is signed out by a restore, and app tokens are gone: a session that was signed
out, or belonged to a password since changed, does not come back with the old data.

**The second-factor key.** The authenticator secrets and recovery codes in a dump are
sealed under the `ARGONAUTH_MFA_KEY` that was in force when the dump was made. If the key
has been changed since, the restored rows cannot be read with the new one: each person with
two-factor is told at sign-in that their two-factor cannot be read and to write to
accounts@lotrtcgpc.net, and is not let in (the log has a warning naming the account). So:

1. Before starting the app, put the key that was in force when the dump was made into
   `ARGONAUTH_MFA_KEY_OLD` in `docker/.env` (it is why retired keys are kept: "Changing The
   Secret Keys").
2. Move every row onto the current key, still with the app stopped:

       cd /srv/argonauth/docker
       docker compose run --rm argonauth python manage.py reencrypt_second_factors

   It must say `0 unreadable`.
3. Empty `ARGONAUTH_MFA_KEY_OLD` again, and start the app: `docker compose up -d`.

`restore.sh` prints this reminder at the end. If the retired key is lost, the rows cannot
be read by anyone: remove two-factor from those accounts (`remove_two_factor`; each person
is emailed) so that they can set it up again.

`docker/secrets/erasures.log` is in the folder that is copied off the droplet by hand
with the signing key. A copy taken before an erasure does not have it: after restoring
the droplet itself from scratch, check the requests you answered as well.

## Changing The Secret Keys

Two keys in `docker/.env`, and one in a file of its own, for different things:

| Key | What it does | If it changes with nothing else done |
|---|---|---|
| `ARGONAUTH_SECRET_KEY` | Signs sessions, the links and codes in emails, and sign-up forms | Everybody is signed out; every reset link, confirmation link and emailed code already sent stops working |
| `ARGONAUTH_MFA_KEY` | Encrypts authenticator secrets and recovery codes in the database | Nobody's two-factor can be read: each person with it is told so at sign-in, and not let in |
| `docker/secrets/oidc_signing_key.pem` | Signs the ID tokens apps are given | See "Changing The Signing Key" below |

**The off-droplet bundle.** The runbook has three things copied off the droplet together:
`docker/.env` (both keys above, the database and mail passwords, the Discord and Google
secrets), `docker/secrets/oidc_signing_key.pem`, and the backup passphrase. Whoever holds
the bundle can do anything the keys allow, and read every dump. Keep it in one place you
trust, and treat it as one thing: if any copy of it may have been seen, all of it has been.

Make a new key with:

    python3 -c "import secrets; print(secrets.token_urlsafe(64))"

A second instance (dev-auth) has keys of its own, never copies of these.

### On principle, with no reason to think a key is known

`ARGONAUTH_SECRET_KEY`:

1. In `docker/.env`, move the current value to `ARGONAUTH_SECRET_KEY_OLD` and put a new
   one in `ARGONAUTH_SECRET_KEY`.
2. `cd /srv/argonauth/docker && docker compose up -d`

Nobody notices: everything signed with the old key still works, and each session moves
onto the new key the next time it is used. A month later, empty `ARGONAUTH_SECRET_KEY_OLD`
and `docker compose up -d` again; anyone who has not visited in that month signs in again.

`ARGONAUTH_MFA_KEY`:

1. In `docker/.env`, move the current value to `ARGONAUTH_MFA_KEY_OLD` and put a new one in
   `ARGONAUTH_MFA_KEY`.
2. `cd /srv/argonauth/docker && docker compose up -d`
3. Rewrite every stored second factor under the new key:

       docker exec argonauth python manage.py reencrypt_second_factors

   It prints how many rows it re-encrypted, how many were already current, and how many it
   could not read. It must say `0 unreadable` (it fails, and names the rows, otherwise).
   It is safe to run again.
4. Empty `ARGONAUTH_MFA_KEY_OLD` in `docker/.env`, and `docker compose up -d`.
5. **Keep the retired key**, off the droplet with the bundle and dated, for as long as a dump
   made before today may still be wanted: 30 days, the dumps' lifetime
   (`ARGONAUTH_BACKUP_KEEP`). Restoring such a dump needs it ("Restoring"). After that,
   destroy it.

### After a leak

What leaked decides what to change:

| What may have been seen | Change |
|---|---|
| `docker/.env` alone | Steps 1 to 6 below (step 6 includes the secrets shared with the other sites) |
| The off-droplet bundle, or the droplet itself (root, a disk image, a snapshot) | All of it: steps 1 to 6, then "After a leak" under "Changing The Signing Key", then a new backup passphrase (below); and treat every dump as read |
| A dump alone | Nothing here; see "What old dumps still give away" |

Treat both keys as known if `docker/.env`, or anything holding a copy of it, may have been
seen. The difference from a routine change: the old secret key is **not** kept, because
while it is in `ARGONAUTH_SECRET_KEY_OLD` the site accepts whatever it signs, and whoever
holds it could confirm an address they do not own or forge a password-reset link from an
old dump.

1. In `docker/.env`: put a new key in `ARGONAUTH_SECRET_KEY` and leave
   `ARGONAUTH_SECRET_KEY_OLD` **empty**. Move the old `ARGONAUTH_MFA_KEY` to
   `ARGONAUTH_MFA_KEY_OLD` (only for the next step: it is how the stored second factors are
   read once more) and put a new one in `ARGONAUTH_MFA_KEY`.
2. `cd /srv/argonauth/docker && docker compose up -d`
3. `docker exec argonauth python manage.py reencrypt_second_factors`, which must say
   `0 unreadable`.
4. Empty `ARGONAUTH_MFA_KEY_OLD` in `docker/.env`, and `docker compose up -d`. From here the
   leaked keys open nothing on the live site. Keep a dated copy of the leaked
   `ARGONAUTH_MFA_KEY` with the bundle for 30 days all the same: a dump made before today can
   only be restored with it (and is then re-encrypted, "Restoring"). It is known already, so
   keeping it gives nothing away that the old dumps do not.
5. End every session, so that the "where you're signed in" lists are emptied too:

       docker exec argonauth python manage.py end_all_sessions --yes

6. Change whatever else was in `docker/.env` that leaked with it: the database passwords,
   the mail password, the Discord and Google secrets, and each
   `ARGONAUTH_NOTIFY_SECRET_<SITE>`. Whoever holds a notify secret can call that site's
   receiver as this site (sign people out there, mark accounts erased, push names), so
   change each one on both sides at once: a new `openssl rand -hex 32` in this `.env` and
   the same value in the other site's setting (RedBook's `SSO_NOTIFY_SECRET`), then
   `docker compose up -d` here and restart the other site. A call made in between is
   refused (`401: refused`, and a mail to the admins) and is not sent again; the site
   catches up at that person's next sign-in there.

**What this costs.** Everybody is signed out and signs in again. Every password-reset link,
email-confirmation link and emailed code sent before step 2 stops working: people press
"Send Again" or "Forgot Your Password?" for a new one. Apps keep their own sessions and
are not affected; their client secrets are not in `docker/.env`. The other sites miss
the calls made while their notify secret and this one's differ.

**What old dumps still give away.** The dumps made before the leak cannot be changed. Each
holds every email address and password hash, and every second factor encrypted under the
old `ARGONAUTH_MFA_KEY`: so anyone with an old dump **and** the leaked keys can read every
authenticator secret and recovery code that existed when it was made. Re-encrypting does
not change those secrets themselves.

- If only `docker/.env` leaked and the dumps did not (they are encrypted with the backup
  passphrase, which is not in `.env`), the dumps are as safe as that passphrase. They age
  out within 30 days; to be rid of them sooner, delete the ones made before the leak once a
  new night's dump exists (locally and in the Space), at the cost of those restore points.
  **This does not hold if the bundle or the droplet leaked**: the passphrase was in it, so
  every dump, the Space's included, has been read; the next point applies.
- If a dump or the database itself may have been read too, treat every second factor as
  known: remove two-factor from every account that has it (the admin's Remove Two-Factor,
  or `remove_two_factor` on the droplet; each person is emailed) and ask them to set it up
  again. Treat password hashes as exposed as well: weak passwords can be guessed from them
  offline, so ask people to change their passwords.

**A new backup passphrase** (when the bundle or the droplet leaked):

    umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(48))" > /root/argonauth-backup-passphrase.new
    mv /root/argonauth-backup-passphrase.new /root/argonauth-backup-passphrase
    /srv/argonauth/deploy/backup.sh          # a first dump under the new one, now, in the foreground

Dumps made before this stay encrypted with the old passphrase: keep the old one with the
bundle only for as long as you keep those dumps, and delete those dumps (locally and in the
Space) as soon as you can do without them. Then copy the new bundle off the droplet,
and destroy the old copies of it.

## Changing The Signing Key

The signing key (`docker/secrets/oidc_signing_key.pem`) signs the ID token each app is given
at sign-in. Its public half is published at `https://auth.lotrtcgpc.net/.well-known/jwks.json`,
where apps that check ID tokens fetch it (and may keep it for up to an hour). GEMP and
RedBook take what they need from userinfo over the back channel, so for them an ID token
matters in two places: an app that checks `auth_time` reads it from the ID token, and an
app's sign-out link sends the ID token back (`id_token_hint`) so that the person is signed
out at once.

The app reads the key at start. While a second file, `docker/secrets/oidc_signing_key.old.pem`,
exists beside it, the key in that file is published as well and still verifies what it
signed, but never signs anything: every new token is signed with the current key. That
file must be the previous key file whole, as it was moved aside: the app refuses to start
if it holds anything else (a public key alone, a key with a passphrase), and says so.

### On principle, with no reason to think it is known

All from the droplet's shell, one at a time, in the foreground:

    docker exec argonauth mv /srv/secrets/oidc_signing_key.pem /srv/secrets/oidc_signing_key.old.pem
    docker exec argonauth python manage.py generate_signing_key
    cd /srv/argonauth/docker && docker compose restart argonauth
    curl -s https://auth.lotrtcgpc.net/.well-known/jwks.json      # two keys now

Then sign in to GEMP and RedBook once each, and sign out from each, to see that both still
work. Copy the new key off the droplet with the bundle.

What the apps see: ID tokens from now on carry the new key's ID (`kid`). An app that checks
ID tokens and still holds the key set from before the change meets a key it does not know;
the usual libraries fetch the key set again when that happens, and one that does not
refuses sign-ins for up to an hour. ID tokens issued before the change still verify, so
sign-out links keep signing people out at once.

**Six months and a week later**, remove the old key and restart. The overlap is set by
the sign-out links: an app keeps the ID token it was given at sign-in for the whole life of
its own session and sends it back as `id_token_hint` when the person signs out, and the hint
counts only while the key that signed it is published. GEMP keeps a session 183 days and
RedBook 180, so a key withdrawn sooner means that people signed in to them since before
the change are asked once to confirm when they sign out there, instead of being signed out
at once. Nothing else needs the old key after the first hour (sign-ins check `auth_time`
in a token made moments before). An app that keeps a session longer than 183 days, or
renews it without a new sign-in, needs the old key longer still for the same reason.

    docker exec argonauth rm /srv/secrets/oidc_signing_key.old.pem
    cd /srv/argonauth/docker && docker compose restart argonauth

### After a leak

Whoever holds the leaked key can sign ID tokens that every app checking them accepts, so
it must stop being published at once; there is no overlap:

    docker exec argonauth rm -f /srv/secrets/oidc_signing_key.old.pem
    docker exec argonauth mv /srv/secrets/oidc_signing_key.pem /srv/secrets/oidc_signing_key.leaked.pem
    docker exec argonauth python manage.py generate_signing_key
    cd /srv/argonauth/docker && docker compose restart argonauth
    curl -s https://auth.lotrtcgpc.net/.well-known/jwks.json      # one key, a new kid
    docker exec argonauth rm /srv/secrets/oidc_signing_key.leaked.pem

What the apps see: every ID token issued before the change is refused. An app that checks
ID tokens must fetch the key set again (restart it if it keeps the key set for longer than
the hour it is told to). A sign-out link that sends an old ID token no longer signs the
person out at once: they are asked to confirm. GEMP's and RedBook's own sessions are not
ended; to end them, sign everybody out there as well. Then copy the new key off the droplet
with the rest of the new bundle.

## When It Stops Answering

`docker ps` shows `(unhealthy)` beside the app container when it has stopped answering
(a health check asks it for a page every 30 seconds). `docker logs argonauth` has the
reason; each request line there starts with the visitor's address as nginx reported it.
Set `ARGONAUTH_ERROR_EMAILS` in `docker/.env` to be mailed when a page fails with a server
error: without it nobody is told. At most one mail is sent for each kind of failure (the
error and the page it happened on) every `ARGONAUTH_ERROR_MAIL_INTERVAL` seconds (15
minutes), and at most ten of all kinds in that time; the next mail of a kind says how many
like it were not sent. Requests refused as the visitor's own fault (4xx) are never mailed,
so a stranger cannot fill the mailbox. Everything is still in `docker logs argonauth`
(a refused request there is one line, without a traceback).

A mail says what failed and where, and nothing a person typed: the exception and its
traceback (the lines of code, not the values they held), the method, the page's URL
pattern (`accounts/password/reset/key/<uidb36>-<key>/`, never the address as typed), the
status, the names of the fields posted (never their values), and the account's ID if it
was known. No password, app secret, cookie, header or query string is ever in one. Mails
start with "[PC Account]".

The app container is capped at 1 GB. Four password checks at once, the most there can
be, take about 550 MB with the app itself (`app/argonauth/hashers.py` has the sum), and
`docker stats argonauth` should show it back at 100 to 150 MB between sign-ins. If the
droplet itself runs short at such a moment, the host's kernel chooses what to kill, and
it may not be this container: check `free -m` before blaming the app.

## Upgrading

    cd /srv/argonauth
    git pull
    cd docker
    docker compose build
    docker compose run --rm argonauth python manage.py migrate
    docker compose up -d
    sudo ../deploy/install-cron.sh        # only if deploy/ changed; safe to run anyway

If the pull changed `deploy/nginx/site.conf.template` (`git diff --stat HEAD@{1} -- deploy/nginx`
lists it), write the site file again and check it before nginx uses it. Skipping this
leaves the droplet on the old file without a word: the limits' zone names, for one, have
changed before now.

    cd /etc/nginx/sites-available
    cp auth.lotrtcgpc.net.conf /root/auth.lotrtcgpc.net.conf.before          # the file in use now
    /srv/argonauth/deploy/nginx-conf.sh > auth.lotrtcgpc.net.conf
    diff /root/auth.lotrtcgpc.net.conf.before auth.lotrtcgpc.net.conf         # what changes
    nginx -t && systemctl reload nginx

If `nginx -t` fails, nothing is reloaded and nginx keeps serving with the file it last
loaded: put the old one back (`cp /root/auth.lotrtcgpc.net.conf.before auth.lotrtcgpc.net.conf`)
until the new one is fixed. If the droplet logs elsewhere than `/var/log/nginx/access.log`,
make that change again in the new file ("nginx").

Signing in is unavailable for the few seconds the container restarts. People already
signed in to Gemp or Red Book are not affected: apps keep their own sessions.

**Upgrade notes.** Things an upgrade changes that an operator must act on:

- *No default names the Council's sites any more.* The sender, the contact address, the
  sites offered after sign-in, the RedBook claim link and the certificate snippet are read
  from `docker/.env` only. On a server the first two are required: the container does not
  start without them, and `nginx-conf.sh` writes nothing without the snippet. Before
  `docker compose up -d` and the nginx re-render, the droplet's `docker/.env` needs (the
  first line is there already if `.env` was copied from the earlier example):

      ARGONAUTH_EMAIL_FROM=Player's Council Accounts <accounts@lotrtcgpc.net>
      ARGONAUTH_CONTACT_EMAIL=accounts@lotrtcgpc.net
      ARGONAUTH_APP_URL_GEMP=https://play.lotrtcgpc.net/gemp-lotr/
      ARGONAUTH_APP_URL_REDBOOK=https://redbook.lotrtcgpc.net/
      ARGONAUTH_APP_URL_WIKI=https://wiki.lotrtcgpc.net/
      ARGONAUTH_APP_URL_FORUM=https://forum.lotrtcgpc.net/
      ARGONAUTH_REDBOOK_URL=https://redbook.lotrtcgpc.net
      ARGONAUTH_NGINX_SSL_SNIPPET=snippets/ssl-example.org.conf

  A dev machine's `docker/.env` needs nothing to start (the sender and contact address fall
  back to `accounts@localhost`), but offers no sites after sign-in until it has, as in
  `.env.local.example` (the browser tests expect these):

      ARGONAUTH_APP_URL_GEMP=http://localhost:17001/gemp-lotr/
      ARGONAUTH_APP_URL_REDBOOK=http://localhost:1300/
      ARGONAUTH_REDBOOK_URL=http://localhost:1300/

- *The nginx template changed* (the error log, the Referer, the waiting page's own limit,
  the snippet from `.env`): write the site file again and reload, as above. `nginx -t`
  must pass; the diff shows a new zone, `<instance>_waiting`.
- *`restore.sh` drops the database before loading a dump*, and refuses a dump of another
  site. Run `migrate` after every restore ("Restoring"). Rehearse it once after this
  upgrade (the last item under "What Was Tested").
- *The `send_notices` job* (every five minutes) is in the cron file already; run
  `install-cron.sh` again after this upgrade all the same, since `deploy/` changed.
- *Migration `accounts 0012` is one-way on MariaDB once used.* It widens the account
  log's detail from 255 characters to any length; going back to `0011` fails
  ("Data too long for column 'detail'") once a line is longer. To go back to code from
  before it, restore a dump made before the upgrade instead of migrating backwards.

- *Second factors stored in the clear are refused.* Rows from before encryption existed
  (only ever on development databases) no longer sign anyone in: their owners are told
  their two-factor cannot be read. Before upgrading a database that may have such rows,
  run `docker exec argonauth python manage.py reencrypt_second_factors` on the old version;
  it must say `0 unreadable`. A dev machine can allow them for one run of that command with
  `ARGONAUTH_MFA_ACCEPT_PLAINTEXT=1` (refused on a server).

**Monthly**, to pick up fixes in the base image: `docker compose build --pull --no-cache`
then `docker compose up -d`. The Python base image is pinned by digest in the
`docker/Dockerfile`; moving to a newer one is a one-line change there, made on purpose.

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
- [ ] Backups encrypted (`ARGONAUTH_BACKUP_PASSPHRASE_FILE`), the passphrase copied off the
      droplet, and, if they go to a Space, a dump's address answers 403 from outside ("Backups").
- [ ] Backup restored once onto a scratch container ("Rehearsing a restore").
- [ ] `ARGONAUTH_ERROR_EMAILS` set to someone who will read it.
- [ ] `ARGONAUTH_MFA_KEY` set, a different value from `ARGONAUTH_SECRET_KEY` (the app refuses
      to start otherwise), and in the off-droplet copy of `.env`.
- [ ] `ARGONAUTH_SECRET_KEY_OLD` and `ARGONAUTH_MFA_KEY_OLD` empty.
- [ ] `auth.lotrtcgpc.net` has no AAAA record, or the droplet's nginx is confirmed to see
      real IPv6 visitor addresses (the limits count a /64 as one visitor either way).
- [ ] Every admin has read "Removing Someone's Two-Factor" in the main README, and knows the droplet command for when all admins are locked out.
- [ ] Each staff account has a working email address: every new mod queue item is emailed to all of them.
- [ ] Two staff accounts (`create_admin`) with two-factor. No seeded dev accounts exist (`seed_dev` refuses
      to run here; confirm `docker exec argonauth python manage.py shell -c "from accounts.models import User; print(list(User.objects.values_list('username', flat=True)))"`).
- [ ] Privacy page read and agreed (`/privacy/`); it is also what Facebook will ask for.
- [ ] Signing key, `.env` and the backup passphrase copied off the droplet.
- [ ] `install-cron.sh` run; the next morning, three lines in `/var/log/argonauth-cron.log`.
- [ ] `ARGONAUTH_NOTIFY_URL_<SITE>` and `ARGONAUTH_NOTIFY_SECRET_<SITE>` set for each site that takes the calls
      ("Telling The Other Sites"), and the check there done once for each.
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

- After the audit of 2026-11-23: `nginx -t` on the site files of two instances together
  (syntax only: not run against traffic, so the new limits, the connection limit and the
  quiet log line for secret links are untested in use); `backup.sh` and `restore.sh`
  against a running MariaDB, plain and encrypted, into a scratch container (sessions and
  tokens absent from the dump and empty after the restore); bursts of 16 wrong
  passwords at the running container, with 100 MiB hashes in 1 GB (72 MiB idle, 480 MiB at
  the peak, 75 MiB five seconds later; in 256 MB, two at once killed the worker); the container
  health check.

- After the third pass: the rendered site file run through nginx 1.24 by the test suite
  (`tests/test_pass3_ops.py`), with every spelling of a reset, confirmation and sign-out
  address, checking what reaches the access log; `restore.sh` with a wrong passphrase, a
  dump cut short and a file that is not a dump (nothing touched in each case), with a
  stand-in for `docker`.

Not tried, and to be checked on the droplet itself:

- The real mail relay's round-trip time (an answer that waits on mail shows how long the
  relay took; the sandbox used a 40 ms stand-in).
- GEMP's and RedBook's receivers: that they answer the calls at all, over https, and what
  they do with an account they have never seen.
- `send_notices` in cron while the container restarts.
- nginx linked against Ubuntu's own zlib (`ldd "$(command -v nginx)" | grep libz`), and
  `/var/log/nginx/error.log` after a deliberate `docker compose restart argonauth` with a
  reset link opened during it: the link must not be there. The error log's level
  (`error`) and who can read it (root, `adm`).
- A restore onto the upgraded schema, before it is needed: into one scratch container
  ("Rehearsing a restore"), last night's dump, then a dump from before the upgrade. After
  the second, `docker exec argonauth_restore_test mariadb -uroot -pscratch -e "SHOW TABLES
  FROM argonauth"` must not list the tables the upgrade added.

- **The copy to the DO Space**, and with it the upload's private setting and the check
  that reads it back. No Space or `s3cmd` was available; that branch of `backup.sh` has
  never run. Do the `curl` check in "Backups" after the first night.
- cron actually firing the jobs, and logrotate rotating the log.
- Anything on the droplet itself; real mail; real Discord and Google.
