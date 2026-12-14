# Running Argonauth

The day-to-day and the rare: what an admin does, what runs by itself, backups and
restoring, changing keys. Setting an installation up is [`deploy/README.md`](../deploy/README.md).

Commands here are written for an installation at `/srv/argonauth` whose instance is called
`argonauth` (the default). For another, the folder is its own checkout and the container
names start with its `ARGONAUTH_INSTANCE`: `docker exec argonauth_dev ...`.

| Section | For |
|---|---|
| [Admin Tasks](#admin-tasks) | Helping a person: disabling, renaming, linking, lost two-factor, erasing |
| [Apps That Sign People In](#apps-that-sign-people-in) | Adding or changing GEMP, RedBook and the like |
| [Scheduled Jobs](#scheduled-jobs) | What runs on a timer, and how to see that it did |
| [Telling The Other Sites](#telling-the-other-sites) | How apps hear of a ban or a rename, and checking that they do |
| [Backups](#backups) and [Restoring](#restoring) | The nightly dump, and putting one back |
| [Changing The Secret Keys](#changing-the-secret-keys), [Changing The Signing Key](#changing-the-signing-key) | On principle, and after a leak |
| [When It Stops Answering](#when-it-stops-answering) | Where to look |
| [Looking At The Database With DBeaver](#looking-at-the-database-with-dbeaver) | Over an SSH tunnel |

## Admin Tasks

Most are done in the admin (`/admin/`, the **Admin Dashboard** link beside a staff member's name). The ones that are commands are run on the server as `docker exec argonauth python manage.py ...`.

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
| Clear out never-verified sign-ups | Done nightly ("Scheduled Jobs"). By hand: `manage.py prune_unverified` |
| Make another admin | `manage.py create_admin <username> <email>` (run with `docker exec -it`; it asks for a password). The first admin of an installation is named in `docker/.env` and made at the first start |
| Register or change an app | "Apps That Sign People In", below |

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
alone: there is no emailed reset. An admin removes it for them. Before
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

If every admin is locked out, the way back is on the server:

    docker exec -it argonauth python manage.py remove_two_factor <username or email> --reason "..."

It shows the account it found and asks you to type the username before it does anything.
The name or address must be spelled as the account has it (upper and lower case aside):
`frodó` is not `frodo`.

## Apps That Sign People In

**GEMP and RedBook are declared in `docker/.env`**, one block each (section 3 of the file):
the address the app takes people back to, where it may send them after sign-out, and the
client secret the two sites share. The app is registered at the next start, and brought up
to date at every start after it, so changing anything about one, its secret included, is
editing its block and:

    cd /srv/argonauth/docker
    docker compose up -d

The container's log says what it did (`app 'redbook' (RedBook): registered`, `updated,
with a new secret`, or `up to date`). The same secret goes into the app's own settings
(RedBook's `SSO_CLIENT_SECRET`). What each app may assert and see is the same in every
installation and is fixed in `app/argonauth/settings.py`.

**Any other app** (a test copy under another name, the reference client) is registered by
command, and is never touched by what `docker/.env` declares:

    docker exec argonauth python manage.py client save wiki-test --name "Wiki (test)" --redirect-uri https://wiki-test.example.org/callback
    docker exec argonauth python manage.py client list
    docker exec argonauth python manage.py client rotate-secret wiki-test

`save` prints the secret once, when the client is first made; it is stored hashed. Running
`save` again replaces the settings and keeps the secret. `--system` is the system the app
may assert links for; `--visible` (repeatable, `gemp` or `gemp:primary`) is whose links it
is shown; `--site` is which site it is told about ("Telling The Other Sites"). The admin
can look at apps but not change them.

Every app gets the same single flow (authorization code with PKCE) and exact redirect
addresses. [`INTEGRATING.md`](INTEGRATING.md) is the guide for whoever builds one.

## Scheduled Jobs

Three jobs run in a container of their own, `argonauth_jobs`, which `docker compose up`
starts with the rest. `app/jobs.py` is the complete list. One more, the backup, runs from
the server's own cron, because it reaches into the database container from outside.
Times are UTC.

| When | Job | What it does | If it stops running |
|---|---|---|---|
| Every 5 minutes | `send_notices` | Tells the other sites of account changes they could not be told of when they happened: a site that was down is tried again here | A site that was unreachable at the moment of a change is not told of it until that person next signs in there. Calls that get through first time are unaffected |
| 04:10 daily | `prune_unverified` | Deletes accounts that never verified an email address in 7 days | Unverified sign-ups pile up and squat on usernames |
| 04:20 daily | `housekeeping` | Deletes expired sessions, app tokens, rate-limit rows, cache rows and username holds; recognised browsers unused for a year; old Link API look-ups; account-log lines older than `ARGONAUTH_ACCOUNT_LOG_DAYS` (what an admin did to an account is kept); what the other sites were told, 30 days after | Those tables grow; nothing visible for months |
| 03:30 daily (server's clock) | `deploy/backup.sh` | "Backups", below | No new backups. Nothing else breaks |

To see that they ran, or why one failed:

    docker logs --tail 30 argonauth_jobs          # a line from each job as it runs; a failure says FAILED
    tail -n 30 /var/log/argonauth-cron.log        # the backup
    ls -lt /srv/argonauth/backups | head -3

`docker ps` shows `(unhealthy)` beside `argonauth_jobs` if its scheduler has stopped. To
run a job now: `docker exec argonauth python manage.py housekeeping`. A daily job whose
time passes while the container is down is not caught up; it runs the next day.

## Telling The Other Sites

GEMP and RedBook keep their own sessions, for months, and a copy of each person's name.
This site calls them when an account is renamed, switched off or on again, erased, signed
out of everything, given a new password or has its links changed, so that a banned account
stops working there at once and not at its next sign-in. What is sent is in
`docs/INTEGRATING.md`, "What This Site Tells You".

A site is told only about accounts it knows: those that have signed in to one of its
clients, or have been linked to an account in the system one of its clients speaks for
(an admin's GEMP link makes GEMP know the account). Never about an account with no
confirmed address. So each app's registration says which site it is. An app declared in `docker/.env` is its
block's site. One registered by command is given a site when it is named after one (`gemp`,
`gemp-dev`, `redbook`) and otherwise has none until told (`client save ... --site gemp`;
`--site none` takes it away). `client list` shows the site of each. Sign-ins to an app
before it had its site do not count: those people count from their next sign-in there.

A site is called once its block in `docker/.env` has the address of its receiving API,
and with it the secret the two sites share:

    ARGONAUTH_NOTIFY_URL_REDBOOK=https://<RedBook>/api/argonauth/v1
    ARGONAUTH_NOTIFY_SECRET_REDBOOK=<the same value as RedBook's SSO_NOTIFY_SECRET>

then `docker compose up -d`. The container refuses to start with an address and no
secret, with an address that is not https, that has a name and password before the
host or a `?` or `#` part, or with a secret under 32 characters. The secret must not be the
site's client secret. A test copy of this site must never be given a live site's address:
it would rename and sign out real people there.

A call is made the moment the change is saved, by one sender in the web process; a change
made by a `manage.py` command is sent before the command ends. One that does not get
through is tried again by the `send_notices` job for a week ("Scheduled Jobs"). Only one
sender runs at a time, so runs never pile up: a run that finds another at work says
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
| `given up: ...` (and a mail to the admins) | A week of trying failed | The site learns at that person's next sign-in. To end a session there sooner, use the site's own admin tools. An `erased` line is the exception: an erased person never signs in again, so once the site is back, `send_notices --tell-again` sends it again |

## Backups

`deploy/install.sh` schedules `backup.sh` nightly. It dumps the database (accounts, links,
the link log, app registrations) with `mariadb-dump`, compressed and encrypted, to
`/srv/argonauth/backups/argonauth-<UTC time>.sql.gz.gpg`, root-only, keeps the newest
`ARGONAUTH_BACKUP_KEEP` (30), and checks the dump is complete before keeping it. To make
one now:

    sudo /srv/argonauth/deploy/backup.sh

**What is not in a dump.** Signed-in sessions, app tokens, rate-limit counters and the
cache: their tables are dumped empty. A dump is therefore not a bundle of live sessions,
and restoring one signs everybody out. Authenticator secrets and recovery codes are in
it, encrypted with `ARGONAUTH_MFA_KEY`, which is in `docker/.env` and not in the dump.

**What a backup does not cover: `docker/.env` and `docker/secrets/`.** Copy both off the
machine by hand, after the first start and again whenever either changes. `secrets/` holds
the signing key and `backup-passphrase`, the one long line the dumps are encrypted with
(made by `install.sh`): without it the dumps cannot be read by anyone, you included.

**To S3-compatible storage as well** (a DigitalOcean Space, say). Fill in the four
`ARGONAUTH_BACKUP_S3_*` lines in `docker/.env` (section 6 of the file) and run
`sudo /srv/argonauth/deploy/install.sh` again, which installs `s3cmd` if it is missing.
Use a bucket of its own for backups, with an access key limited to it, and never one that
serves files to the public: a bucket keeps an object private by one setting on that
object, the file names are predictable, and nothing else would stand between a dump and
the world. The script uploads each dump private, then reads the object's access list back
and fails loudly if it is public. After the first night, check once by hand that the world
cannot fetch one. This must answer 403:

    curl -sI https://<bucket>.<endpoint>/<folder>/$(sudo ls -1t /srv/argonauth/backups | head -1) | head -1

A dump is only ever copied encrypted. If the copy fails (a wrong key, storage that is
away), the job fails loudly in `/var/log/argonauth-cron.log` after writing the local dump.

### Rehearsing A Restore

Worth doing once before it is needed. Into a throwaway database container, touching
nothing real:

    docker run -d --name argonauth_restore_test -e MARIADB_ROOT_PASSWORD=scratch mariadb:11.4
    sleep 20
    sudo ARGONAUTH_DB_CONTAINER=argonauth_restore_test /srv/argonauth/deploy/restore.sh "$(sudo ls -1t /srv/argonauth/backups/*.sql.gz* | head -1)"
    # it says it was a rehearsal, and prints none of the steps that follow a real restore
    docker exec argonauth_restore_test mariadb -uroot -pscratch -e "SELECT COUNT(*) FROM argonauth.accounts_user"
    docker rm -f argonauth_restore_test

## Restoring

A restore replaces the database: it is dropped and made again from the dump, so that it
then holds exactly what the dump holds, whatever the code has added since.

    cd /srv/argonauth/docker
    docker compose stop argonauth argonauth_jobs
    sudo ../deploy/restore.sh /srv/argonauth/backups/argonauth-<time>.sql.gz.gpg
    docker compose run --rm argonauth python manage.py migrate     # always; see below
    # the erasures it lists, and the second-factor key if it changed (below), then:
    docker compose up -d

`restore.sh` prints these steps itself as it finishes, with the erasures filled in.

**Migrations.** A dump made before an upgrade (the usual one to reach for when an upgrade
goes wrong, with the code left as it is now) lacks the tables and columns the upgrade
added. `migrate` adds them; on a dump as new as the code it does nothing. The site would
do the same by itself at its next start, but the erasure commands below must run before the
site is started and need the tables, so it is run by hand here, first. To go back to the older code as
well, check out that code first, build, and restore then; `migrate` has nothing to do.

The script first decrypts the dump (with `docker/secrets/backup-passphrase`) into a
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
two-factor is told at sign-in that their two-factor cannot be read and to write to the
contact address, and is not let in (the log has a warning naming the account). So:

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

`docker/secrets/erasures.log` is in the folder that is copied off the machine by hand.
A copy taken before an erasure does not have it: after rebuilding the machine itself from
scratch, check the requests you answered as well.

## Changing The Secret Keys

Two keys in `docker/.env`, and one in a file of its own, for different things:

| Key | What it does | If it changes with nothing else done |
|---|---|---|
| `ARGONAUTH_SECRET_KEY` | Signs sessions, the links and codes in emails, and sign-up forms | Everybody is signed out; every reset link, confirmation link and emailed code already sent stops working |
| `ARGONAUTH_MFA_KEY` | Encrypts authenticator secrets and recovery codes in the database | Nobody's two-factor can be read: each person with it is told so at sign-in, and not let in |
| `docker/secrets/oidc_signing_key.pem` | Signs the ID tokens apps are given | See "Changing The Signing Key" below |

**The copy kept off the machine.** Two things are copied off the server together:
`docker/.env` (both keys above, the database and mail passwords, the Discord and Google
secrets, and the secrets shared with each app) and the `docker/secrets/` folder (the
signing key, the backup passphrase, the list of erasures). Whoever holds the copy can do
anything the keys allow, and read every dump. Keep it in one place you trust, and treat it
as one thing: if any copy of it may have been seen, all of it has been.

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
5. **Keep the retired key**, off the machine with the copy and dated, for as long as a dump
   made before today may still be wanted: 30 days, the dumps' lifetime
   (`ARGONAUTH_BACKUP_KEEP`). Restoring such a dump needs it ("Restoring"). After that,
   destroy it.

### After a leak

What leaked decides what to change:

| What may have been seen | Change |
|---|---|
| `docker/.env` alone | Steps 1 to 6 below (step 6 includes the secrets shared with the apps) |
| The copy kept off the machine, or the server itself (root, a disk image, a snapshot) | All of it: steps 1 to 6, then "After a leak" under "Changing The Signing Key", then a new backup passphrase (below); and treat every dump as read |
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
   `ARGONAUTH_MFA_KEY` off the machine for 30 days all the same: a dump made before today can
   only be restored with it (and is then re-encrypted, "Restoring"). It is known already, so
   keeping it gives nothing away that the old dumps do not.
5. End every session, so that the "where you're signed in" lists are emptied too:

       docker exec argonauth python manage.py end_all_sessions --yes

6. Change whatever else was in `docker/.env` that leaked with it: the database passwords,
   the mail password, the Discord and Google secrets, and for each app both
   `ARGONAUTH_CLIENT_<SITE>_SECRET` and `ARGONAUTH_NOTIFY_SECRET_<SITE>`. Whoever holds an
   app's client secret can finish sign-ins as that app, and whoever holds a notify secret
   can call that site's receiver as this site (sign people out there, mark accounts
   erased, push names). So change each on both sides at once: a new `openssl rand -hex 32`
   in this `.env` and the same value in the other site's setting (RedBook's
   `SSO_CLIENT_SECRET` and `SSO_NOTIFY_SECRET`), then `docker compose up -d` here and
   restart the other site. Sign-ins to that app fail in between. A call to its receiver
   made in between is refused (`401: refused`, and a mail to the admins) and is not sent
   again; the site catches up at that person's next sign-in there.

**What this costs.** Everybody is signed out and signs in again. Every password-reset link,
email-confirmation link and emailed code sent before step 2 stops working: people press
"Send Again" or "Forgot Your Password?" for a new one. Apps keep their own sessions, so
nobody is signed out of them; sign-ins to an app fail, and it misses the calls made to
it, for as long as its two secrets and this site's differ.

**What old dumps still give away.** The dumps made before the leak cannot be changed. Each
holds every email address and password hash, and every second factor encrypted under the
old `ARGONAUTH_MFA_KEY`: so anyone with an old dump **and** the leaked keys can read every
authenticator secret and recovery code that existed when it was made. Re-encrypting does
not change those secrets themselves.

- If only `docker/.env` leaked and the dumps did not (they are encrypted with the backup
  passphrase, which is not in `.env`), the dumps are as safe as that passphrase. They age
  out within 30 days; to be rid of them sooner, delete the ones made before the leak once a
  new night's dump exists (locally and in the storage), at the cost of those restore points.
  **This does not hold if the copy or the server leaked**: the passphrase was in it, so
  every dump, the storage's included, has been read; the next point applies.
- If a dump or the database itself may have been read too, treat every second factor as
  known: remove two-factor from every account that has it (the admin's Remove Two-Factor,
  or `remove_two_factor` on the server; each person is emailed) and ask them to set it up
  again. Treat password hashes as exposed as well: weak passwords can be guessed from them
  offline, so ask people to change their passwords.

**A new backup passphrase** (when the copy or the server leaked):

    sudo mv /srv/argonauth/docker/secrets/backup-passphrase /srv/argonauth/docker/secrets/backup-passphrase.old
    sudo /srv/argonauth/deploy/install.sh    # makes a new one, and changes nothing else
    sudo /srv/argonauth/deploy/backup.sh     # a first dump under the new one, now, in the foreground

Dumps made before this stay encrypted with the old passphrase; to restore one, put the old
file back under its name for the length of the restore. Keep the old one only for as long
as you keep those dumps, and delete those dumps (locally and in the storage) as soon as you
can do without them. Then take a new copy off the machine, and destroy the old copies of it.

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

All from the server's shell, one at a time, in the foreground:

    docker exec argonauth mv /srv/secrets/oidc_signing_key.pem /srv/secrets/oidc_signing_key.old.pem
    docker exec argonauth python manage.py generate_signing_key
    cd /srv/argonauth/docker && docker compose restart argonauth
    curl -s https://auth.lotrtcgpc.net/.well-known/jwks.json      # two keys now

Then sign in to GEMP and RedBook once each, and sign out from each, to see that both still
work. Take a new copy of `docker/secrets/` off the machine.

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
ended; to end them, sign everybody out there as well. Then take a new copy of
`docker/secrets/` off the machine.

## When It Stops Answering

`docker ps` shows `(unhealthy)` beside the app container when it has stopped answering
(a health check asks it for a page every 30 seconds). `docker logs argonauth` has the
reason; each request line there starts with the visitor's address as nginx reported it.
A container that will not start at all says why in the last lines of the same log: a
setting in `docker/.env` that is missing or unsafe is named there.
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
machine itself runs short at such a moment, the host's kernel chooses what to kill, and
it may not be this container: check `free -m` before blaming the app.

## Looking At The Database With DBeaver

The database listens only on the server's own `127.0.0.1:3310`, so DBeaver reaches it
through an SSH tunnel: DBeaver logs in to the server over SSH and talks to the database
from there. Step by step, in DBeaver on your own machine:

1. **Database → New Database Connection → MariaDB → Next.**
2. On the **Main** tab. These describe the database *as seen from the server*:
   - Server Host: `127.0.0.1`
   - Port: `3310`
   - Database: `argonauth`
   - Username: `argonauth`
   - Password: the `MARIADB_PASSWORD` from `/srv/argonauth/docker/.env`
3. On the **SSH** tab, tick **Use SSH Tunnel**. These describe how to reach the server:
   - Host/IP: the server's address (the one you SSH to)
   - Port: `22`
   - User Name: `root` (or whichever user you log in to the server as)
   - Authentication Method: **Public Key**, and Private Key: the same key file your SSH client or
     PuTTY uses for that server. If that file ends in `.ppk`, DBeaver wants OpenSSH
     format: in PuTTYgen, load it and use **Conversions → Export OpenSSH key**, and point
     DBeaver at the exported file.
   - Press **Test tunnel configuration**. It should say connected.
4. **Test Connection**, then **Finish**.

If the tunnel test fails, the problem is SSH (address, user, key), not the database. If
the tunnel works and the connection test fails, it is the Main tab (port 3310, password).

The same tunnel from a terminal, for any other tool, is one command; while it runs,
`127.0.0.1:3310` on your own machine is the server's database:

    ssh -N -L 3310:127.0.0.1:3310 root@<server address>
