# Integrating An App With Argonauth

For anyone wiring an app (GEMP, RedBook, the wiki, the forum) up to Argonauth: what the
contract between them looks like on the wire, and how to run an Argonauth to build against.

`client/reference_client.py` is a complete, working integration in about 300 lines of
standard-library Python. When this file and that one disagree, the code is right; say so.

## Run A Local Argonauth

    cd docker
    copy .env.local.example .env       (once; cp on Linux/macOS)
    docker compose up --build

On Linux, create the two writable folders first, or the container stops and tells you to:

    mkdir -p static secrets && sudo chown 10001:10001 static secrets

It comes up at **http://localhost:1630** with these already in place (`seed_dev`, re-applied
at every start):

| Person | Sign in as | Links |
|---|---|---|
| Frodo Baggins | `frodo` or `frodo@example.com` | Gemp `900001` "Frodo" (primary, password), Gemp `900002` "Underhill" (created), TLHH `881` (email), CobraCards `42` (password) |
| Samwise | `sam` | Gemp `900003` "SamGamgee" (session) |
| Peregrin Took | `pippin` | None: the "do you already play here?" case |
| Admin | `admin` | None. Staff; `/admin` also asks for a two-factor code: `docker exec argonauth python manage.py dev_admin_code` |

Every password is `argonauth-dev-password`. Mail goes to Mailpit at http://localhost:1631.

| Client ID | Secret | Redirect address | Asserts links for | Sees links for |
|---|---|---|---|---|
| `gemp-dev` | `gemp-dev-secret` | `http://localhost:17001/gemp-lotr-server/sso/callback` | `gemp` | `gemp` (all) |
| `redbook-dev` | `redbook-dev-secret` | `http://localhost:1300/login/callback` | nothing | `tlhh`, `cc` (all), `gemp` (primary only) |
| `reference-client` | `reference-client-secret` | `http://localhost:1632/callback` | `gemp` | `gemp`, `tlhh`, `cc` (all) |

`gemp-dev` may return after sign-out to `http://localhost:17001/gemp-lotr/ng/login`.

The redirect addresses are where each app is thought to run locally (Gemp's from
`APP_PORT=1700${SERVID}` with `SERVID=1` in its `docker/.env`). **If yours differs,
re-register the client**; the address must match character for character, port included:

    docker exec argonauth python manage.py client save gemp-dev --name "Gemp (dev)" --system gemp --visible gemp --redirect-uri http://localhost:17002/gemp-lotr-server/sso/callback --post-logout-uri http://localhost:17002/gemp-lotr/ng/login

That keeps the secret. Options you leave out of `client save` (`--post-logout-uri`,
`--system`, `--visible`) keep what the client already has; give `none` to remove one. The
command prints how the client stands afterwards. `seed_dev` puts the table above back at the next container start, so
tell the Argonauth instance the right address and it will be changed in the seed.

**An app in a container cannot reach `localhost:1630`.** Its server-to-server calls (token,
userinfo, keys, the Link API) go to the Docker host instead: `http://host.docker.internal:1630`,
which a local Argonauth also answers at (`ARGONAUTH_EXTRA_HOSTS`). The browser still uses
`http://localhost:1630`, and that is the issuer in every token and every address in the
discovery document whichever name it was fetched at: check `iss` against the public address,
and swap the host yourself for the calls your server makes. On a server there is no
such thing: an app's server uses the public https address like everyone else.

**A test or dev copy of an app is never a client of production Argonauth.** Links are keyed
by your own IDs (Gemp: `player.id`), and a test server's IDs are production's IDs for
different people: one assertion from a test Gemp would hand a real player's account to
someone else. Test servers sign in against a dev Argonauth with its own database.

To watch a login work before writing any code: `python client/reference_client.py`, open
http://localhost:1632.

## Signing Someone In

OpenID Connect, authorization-code flow. Everything is at fixed paths, also listed in the
discovery document at `/.well-known/openid-configuration`.

**1. Send the browser to Argonauth.**

    GET http://localhost:1630/identity/o/authorize
        ?response_type=code
        &client_id=gemp-dev
        &redirect_uri=<a registered address, exactly>
        &scope=openid profile links
        &state=<random; kept in THIS BROWSER'S session and checked on return: see below>
        &nonce=<optional; random, comes back inside the ID token>
        &code_challenge=<base64url(sha256(verifier)), no padding>
        &code_challenge_method=S256

- **PKCE with S256 is required of every client.** No challenge, or `plain`, is refused.
- Someone not signed in at Argonauth signs in (or signs up) first and then bounces back.
- **Someone already signed in at Argonauth is asked first:** "Sign in to *your app* as
  *them*?", with **Proceed** and **Use A Different Account**. The second signs that
  browser out of the PC account and shows the sign-in page; whoever signs in there bounces
  back to you with no second question. The page is not shown to someone who signed in (or
  registered, or re-entered a password for you) within the last two minutes and has not
  been through to an app since: they have just said who they are. So someone who signs
  in on the way to you is not asked as well, and someone whose PC session was already
  there, from an earlier day or from another app, is. Your callback is the same for both.
- **To renew for a person you already have a session for, ask with `prompt=none`**
  (below), which never shows that page. A plain request in the middle of your own flow
  (a new token for the Link API, say) would stop at "Sign in to your app as them?".
- Mistakes in `client_id`, `redirect_uri` or PKCE show an error page on Argonauth and are
  **not** redirected back to you. Other errors come back as `?error=...&state=...`.
- `request` and `request_uri` (request objects) are not offered: they come back as
  `error=request_not_supported` and `error=request_uri_not_supported`. Nor are resource
  indicators: `resource` comes back as `error=invalid_target`, here and at the token endpoint.
- `prompt=none` never shows a page: someone signed in at Argonauth comes back with a code,
  anyone else with `error=login_required`. **Check `sub` when it comes back:** the PC
  session in that browser may by now be another person's (two people at one machine), and
  the answer is then about them. If it is not the person your session is for, end that
  session and treat it as a new sign-in. On `login_required`, send an ordinary request. So does someone whose session is older than a
  `max_age` you sent with it. `prompt=none` together with any other value is
  `error=invalid_request`.
- `max_age` is whole seconds in the digits 0 to 9 (at most ten of them). Anything else
  (`-1`, `+300`, `1.5`, a space, other scripts' digits) comes back as `error=invalid_request`;
  an empty `max_age=` counts as none sent.
- `prompt=login`, or `max_age=<seconds>`, asks for a fresh sign-in: the person re-enters
  their password (or signs in) before coming back. **Asking is not enough: check
  `auth_time`.** The request travels through the person's browser, which can drop
  `prompt=login` or `max_age` from it; an app that needs a fresh sign-in (before something
  destructive, or on a shared machine) must read `auth_time` from the ID token and refuse
  one that is too old. This is the one case where you do need to verify the ID token.
- **`auth_time`** is when the browser session that asked last proved who it is: signed in
  (by password, emailed code, Discord or Google, or by confirming the email address while
  registering) or re-entered a password or code. Whole seconds since 1970. It belongs to
  that session alone: signing in on another device does not move it. A session that cannot
  say when it signed in gets ID tokens **without** `auth_time`, and any `max_age` or
  `prompt=login` from it is asked. Treat a missing `auth_time` as "not fresh", never as
  "no check needed".
- A `nonce`, if you send one, is in the ID token of that sign-in as the `nonce` claim,
  unchanged. None sent, none there.

**`state` and the PKCE verifier belong to the browser that started the sign-in.** Make
them when you redirect that browser, keep them in that browser's own session (your
framework's session, a signed cookie), and at the callback accept the code only if the
`state` that came back is the one in the session of the browser presenting it. Then delete
both. "Server-side" is not enough: kept in a global, or in a table looked up by the `state`
value alone, they let an attacker start a sign-in as themselves and hand the finished
callback address to a victim, whose browser is then signed in to your app as the attacker.
Whatever the victim then does is done to the attacker's account: in a "connect your
existing account" flow, the victim's old account is linked to the attacker's PC account.
`client/reference_client.py` shows the pattern.

**A sign-in you start may never come back to the browser that started it.** Someone new
who registers on the way into your app is mailed a link to confirm their email address.
If they open it on another device, or in another browser (on a phone, the mail app's own
browser is a different browser from the one they registered in), the confirmation happens
there, and:

- the browser that started your sign-in may never reach your callback: the person may
  close it, or come back to it later and only then finish signing in;
- the other browser may land on your app's sign-in start without your `state` (from a
  link in Argonauth's pages or their own bookmark), or may land signed out at Argonauth
  and need to press your app's sign-in again.

So: a callback whose `state` is not in this browser's session is not an attack to alarm
anyone about. Show "Sign-in did not finish here. Sign in again" with a button that starts
a fresh sign-in, never a dead end. Do not keep anything from the first browser's attempt
that the person would need in the second (a half-filled form, a "connect your old
account" choice): ask again after they sign in. Pending sign-in state you keep should
expire by itself (minutes, not days), since many will never complete.

**2. Swap the code, server to server.**

    POST http://localhost:1630/identity/o/api/token
    Authorization: Basic base64(client_id:client_secret)
    Content-Type: application/x-www-form-urlencoded

    grant_type=authorization_code&code=<code>&redirect_uri=<same address>&code_verifier=<verifier>

    200 {"access_token": "...", "token_type": "Bearer", "expires_in": 600, "scope": "...", "id_token": "..."}

- The code works once, and for 60 seconds. There is **no refresh token**, ever.
- A wrong client secret is `401 {"error": "invalid_client"}` with
  `WWW-Authenticate: Basic realm="PC Account", charset="UTF-8"`, whether you sent the
  secret by Basic or in the body. Other refusals are `400`, with the error codes of RFC 6749
  section 5.2 (`invalid_grant` for a bad, used or expired code or verifier).
- **Limits.** Checking a secret is deliberately slow (about a tenth of a second). Your right
  secret is checked once and then remembered for as long as you keep using it, and for 30
  days after the last use: while remembered it is never counted or checked again. It is
  forgotten when the secret is rotated, and when a restore empties Argonauth's cache.
  Every other check counts, per minute:
  - 30 for your client from one address (`ARGONAUTH_SECRET_CHECKS_PER_ADDRESS`). A check
    that turns out right is not counted, so only your server's own wrong secrets use these up;
  - 120 wrong ones for your client from all addresses together
    (`ARGONAUTH_SECRET_CHECKS_PER_CLIENT`), held only against an address that has itself
    sent your client a wrong secret within the minute. An address that has not (your
    server, a new server, the first call after a rotation or a restore) is never refused
    for what other addresses sent.

  So your right secret is refused only for what your own address did: when it has sent
  about 30 wrong secrets for your client in the minute, or has sent one and the 120 are used
  up (another process of yours still holding an old secret, say). The counts are per client, so another app on your server with a stale
  secret never uses up yours. The same counts cover the Link API.
- A refusal for too many checks is `429` with `Retry-After`: the seconds left until the
  count that refused it runs out. Wait that long. Its body is
  `{"error": "invalid_request", "error_description": "..."}`: RFC 6749 has no error code
  for "not now" at the token endpoint, and `invalid_request` is the one that claims neither
  your secret, the code nor the scope is wrong. Act on the status `429`, not on the code.
- **A right secret can be answered `429` too**, with `Retry-After: 1`, while the site is
  busy checking other apps' secrets: it was not looked at. Send the same request again,
  with the same code, after that second. The code is still good: it lasts 60 seconds and
  a refused request did not use it. It happens only to a secret the site has not seen
  lately, from an address it has not seen it from (the first call after a rotation, a
  restore, or a move to a new server), and only during a flood of other requests.
- The access token lasts ten minutes. Use it now; then your own session takes over.

**3. Ask who it is.**

    GET http://localhost:1630/identity/o/api/userinfo
    Authorization: Bearer <access_token>

    200 {
      "sub": "760f5b53-1a93-4a03-91a7-d812c8f0fc23",
      "preferred_username": "frodo",
      "display_name": "Frodo Baggins",
      "name": "Frodo Baggins",
      "email": "frodo@example.com",
      "email_verified": true,
      "locale": "en",
      "links": [
        {"system": "gemp", "id": "900001", "name": "Frodo", "proof": "password", "primary": true},
        {"system": "gemp", "id": "900002", "name": "Underhill", "proof": "created"}
      ]
    }

| Scope | Adds |
|---|---|
| `openid` | `sub`. Always the same for the same person; the only thing to store as their identity |
| `profile` | `preferred_username`, `display_name`, `name` (same value as `display_name`), `locale` |
| `email` | `email`, `email_verified` (always `true`: an account cannot exist without a verified address) |
| `links` | `links`, in the userinfo response only, and only for the systems your client is set up to see |

- `primary` is present (and `true`) only on the primary link of a system.
- `locale` is one of `en`, `fr`, `cs`, `pl`, `pt-br`, `es`, `de`, `it`.
- Reading claims from userinfo means you need no JWT library. The `id_token` is a normal
  signed one (RS256, keys at `/.well-known/jwks.json`) if you would rather verify that;
  it never contains `links`. The signing key can be changed (`docs/OPERATIONS.md`, "Changing
  The Signing Key"): if you verify ID tokens, fetch the key set again when you meet a `kid`
  you do not know, and do not keep the key set longer than the endpoint's `Cache-Control`
  says (an hour).
- Username, display name and email all change. Overwrite your copies at every login.

**The person is `sub`, and only `sub`.** Never find or adopt one of your own accounts
because its username or email equals the one in this answer. Usernames are not reserved
for the people who hold them elsewhere (anyone may register a PC account named after
somebody's Gemp account), and a name someone changed away from is free again after 30
days. An existing account of yours becomes this person's only through a link they proved
(the Link API, below), or through your own check of your own password.

**Your session outlives theirs.** Your app's session is your own, and carries on until
you end it. Argonauth calls your server when an account is switched off, erased, signed
out of everything or renamed, so that you can end it or bring your copy up to date then
(What This Site Tells You, below): build that receiver. Without one, keep your session
as short as you would want a banned account to keep working, or sign the person in again
(silently, `prompt=none`) every so often; a disabled account gets `login_required`.

A PC account session lasts six months from last use (a staff member's 30 days), so on a
shared machine "Sign in" may find the previous person still signed in. Argonauth then
asks whose sign-in it is ("Sign in to your app as them?", above), and your own pages should
say plainly who is signed in. That question is a courtesy to the person, not something to
build on: where it matters that the person is present, ask with `prompt=login` and check
`auth_time`.

**Signing out.** End your own session. To also end the Argonauth session, send the browser to

    GET /identity/o/logout
        ?client_id=<id>                                   required
        &post_logout_redirect_uri=<a registered address>  required to come back; character for character
        &state=<anything>                                 optional; comes back as ?state=
        &id_token_hint=<the ID token>                     optional, and worth sending: see below

- **With `id_token_hint`** (the ID token you were given for the person who is signed in):
  the PC account's session ends at once and the browser comes straight back to you. The
  person already pressed "Log Out" in your app; they are not asked again. An expired ID
  token is fine as a hint, so keep the one from sign-in for the life of your session.
- **Without it**, or with a token that is someone else's, the person is asked once to
  confirm, then sent to your address. That page names your app only for the person's own
  token; for anyone else's it is the same as with no token.
- Someone already signed out is sent straight to your address.
- The address must be one registered for your client with `--post-logout-uri`, exactly:
  no added query string, no other path. Send your own data back in `state`. Anything
  else is refused on Argonauth's own page, and the person is not signed out.

## What This Site Tells You

Argonauth calls your server when something happens to an account your site knows, so that
you need not wait for the person's next sign-in to learn of it. You build the receiving
side; Argonauth is given its address and a secret (`ARGONAUTH_NOTIFY_URL_<SITE>` and
`ARGONAUTH_NOTIFY_SECRET_<SITE>` in its `docker/.env`, where `<SITE>` is `GEMP`, `REDBOOK`,
`WIKI` or `FORUM`). A site with no address there is not called. The notify secret is a
value of its own: never your OIDC client secret.

**Which accounts you are told about.** Only those your site knows, and only once they have
a confirmed email address:

- A site comes to know an account when a sign-in to one of its clients completes (your
  server redeems the code at the token endpoint). Your clients say which site they are
  (`manage.py client save --site gemp`); a dev and a live client of one site are one site.
  The sign-in itself causes no call: you learn the account from it. Nothing that happened
  before it is sent afterwards.
- Or when a link is made for the account in the system one of your clients speaks for
  (`--system`: GEMP's links for GEMP, the wiki's for the wiki, the forum's for the forum),
  however it is made: your own Link API call, an admin, a command. That link's own
  `/links` call is sent. A system your client is only shown (`--visible`) does not count,
  so RedBook comes to know an account only by a sign-in.
- From then on your site knows the account for good: later calls of every kind reach you,
  removing that link included.

**You are not told about every account**, and must not rely on hearing of one before it
signs in to you. An account nobody has confirmed is told to no site.

Every call is a `POST` under the address you gave, with
`Authorization: Bearer <the secret>`. Compare the secret in constant time and answer `401`
if it is wrong. `<sub>` is the account's `sub`, as in the ID token.

| Call | Body | When | What you should do |
|---|---|---|---|
| `POST /accounts/<sub>` | The claims, as JSON | The username, display name, primary email address or language changed; an address was confirmed; the account was switched on again | Write them over your copy |
| `POST /accounts/<sub>/disabled` | None | The account was switched off | End every session of theirs (always sent with `signed-out` too) |
| `POST /accounts/<sub>/erased` | None | The account was erased or deleted | Confirm it first (below); then end every session and blank what you hold of their email and name as your own rules require |
| `POST /accounts/<sub>/signed-out` | None | The account was signed out of everything: switched off, an admin's remedy, or everyone at once after a leaked key | End every session of theirs |
| `POST /accounts/<sub>/password` | None | Its password was changed or reset | End every session of theirs but, if you can tell, the one that browser is using; ending all is fine |
| `POST /accounts/<sub>/links` | None | A link to one of its old accounts was made, removed or changed | Ask for its links as they are now (`GET /api/v1/links?sub=<sub>`, in The Link API below) and write them over your copy |

The claims are the ones userinfo gives for `openid profile email`, all of them and not
only what changed:

    {"sub": "760f5b53-...", "preferred_username": "Underhill", "display_name": "Mr Underhill",
     "name": "Mr Underhill", "locale": "en", "email": "frodo@example.com", "email_verified": true}

The rules both sides keep:

- **The secret is the only proof** that a call is Argonauth's: there is no signature, time
  or nonce. Require https, never log the `Authorization` header, and before anything that
  cannot be undone (blanking an erased account's data) confirm it with a look-up: an
  erased or deleted account answers `"active": false` at `GET /api/v1/links?sub=<sub>`.
  Trust the claims no further than you trust userinfo.
- **`email_verified` can be `false`.** An account is told only once it has a confirmed
  address, but the claims carry its primary address as it is, and nothing promises that
  one is confirmed. Do not send mail that recovers an account to an address marked `false`.
- **Do not keep a "disabled" state.** A switched-off account that is switched on again is
  told only as a claims call; end sessions on `disabled`, but never refuse later sign-ins
  because of it.
- **Every call is safe to repeat**, and may arrive more than once. Each says what is true
  now, not what happened: act on it the same way however often it comes.
- **A `sub` you have never seen is not an error.** Answer `200` and do nothing.
- **Answer quickly.** Argonauth waits ten seconds for the first line of your answer, in
  all, and never reads the body: send none. Do slow work after answering.
- **What your answer means.** Any `2xx`: done. `5xx`, `429` or no answer: sent again after
  1, 5 and 15 minutes, 1, 3, 6 and 12 hours, then twice a day for a week, then given up.
  `404`, `405` or `501`: you have not built that call; it is not sent again. The first
  three calls are the ones to build first; the last three may be left until you want
  them. A redirect (`3xx`) is not followed and not sent again, and Argonauth's admins are
  mailed; so is any other `4xx`. `/links` may well answer `503` when you cannot ask for the
  links just then: it is sent again, and holds nothing else back.
- **Order.** Calls of different kinds about one account do not wait for one another, and
  the ones that end sessions are sent first. Of one kind, only the newest is sent; after
  `erased`, nothing else about that account is.
- **When.** A call is made the moment the change is saved, and arrives within a second or
  so; one that did not get through comes again within five minutes of being due.
- **A missed call must not matter for long.** Still write the claims over your copy at
  every sign-in, as now.

## The Link API

For Gemp, the wiki and the forum: telling Argonauth "this person just proved they own this
account of mine". For every app, Red Book included: asking which old accounts a PC account
has (An Account's Links, By `sub`, below).

**Gemp: report every account you create for a signed-in Argonauth person**, with proof
`created`. Gemp alone creates Gemp accounts, with its own checks;
Argonauth only records whose they are. Any limit on how many a person may create is Gemp's.

    POST http://localhost:1630/api/v1/links
    Authorization: Basic base64(client_id:client_secret)      which app is speaking
    X-Argonauth-User-Token: <the person's access token>       which person, proving they are present
    Content-Type: application/json

    {"external_id": "12345", "external_name": "Frodo", "proof": "password"}

- `external_id` is your account's own permanent ID **as a string** (Gemp: `player.id`). Never the name.
  It must be in its one plain form, exactly as your database prints it: for Gemp, the wiki
  and the forum, digits only with no leading zero, sign, space or decimal point (`"12345"`;
  not `"012345"`, `" 12345"` or `"12345.0"`). Anything else is `400 bad_request`, for
  lookups too. Other systems: lower-case letters, digits and `. _ : -`.
- The system is not in the body. It comes from your client's registration.
- The token must be one Argonauth issued **to your client**, and unexpired. In practice:
  call this within ten minutes of the sign-in. After that, get a new token with a
  `prompt=none` request (nothing is shown if they still have a session; check that `sub`
  is still theirs), and fall back to an ordinary sign-in on `login_required`.

| Status | `error` | Meaning |
|---|---|---|
| `201` | | Linked. Body is the link |
| `200` | | Already linked to this same person. Body is the link. Safe to retry |
| `400` | `bad_request` | Body is not the three text fields above |
| `401` | `invalid_client` | Client ID or secret wrong |
| `401` | `invalid_user_token` | Token missing, expired, or issued to a different client |
| `403` | `proof_not_allowed` | That proof is not accepted for your system (below) |
| `403` | `no_system` | Your client is not registered to assert links |
| `409` | `linked_elsewhere` | That account belongs to a different Argonauth account. Show "contact an admin"; you are not told whose |
| `422` | `over_limit` | This person already has the most links allowed for your system |
| `429` | `rate_limited` | Slow down |

Success body, and each error as `{"error": "...", "message": "..."}`:

    {"system": "gemp", "id": "12345", "name": "Frodo", "proof": "password",
     "primary": true, "sub": "760f5b53-...", "linked_at": "2026-11-21T05:14:40+00:00"}

| System | Links per Argonauth account | Proofs an app may assert |
|---|---|---|
| `gemp` | Many; the first is primary | `password`, `session`, `created` |
| `wiki` | One | `session`, `password`, `email` |
| `forum` | One | `session`, `password`, `email` |

`admin` is never accepted from an app: an admin link is made by an admin, in Argonauth.

**Looking a link up** (your profile page, your admin tools). Client credentials only:

    GET http://localhost:1630/api/v1/links/12345
    Authorization: Basic base64(client_id:client_secret)

    200 {"linked": false, "system": "gemp", "id": "12345"}
    200 {"linked": true, "system": "gemp", "id": "12345", "name": "Frodo", "proof": "password",
         "primary": true, "sub": "760f5b53-...", "linked_at": "...", "active": true}

It answers only for your own system. Not-linked is a `200`, not a `404`. `active` is false
once nobody can sign in to the PC account (switched off, erased, or a sign-up never
confirmed): if you still hold a session for it, end it.

**An account's links, by `sub`** (when you are told its links changed, or whenever you
want them as they are now). Client credentials only; the person need not be there:

    GET http://localhost:1630/api/v1/links?sub=760f5b53-...
    Authorization: Basic base64(client_id:client_secret)

    200 {"sub": "760f5b53-...", "active": true,
         "links": [{"system": "gemp", "id": "12345", "name": "Frodo", "proof": "password",
                    "primary": true, "linked_at": "..."}]}

- `links` is what userinfo's `links` would be for your client at a sign-in: the systems your
  client is registered to see (`--visible`), and for a system it sees as `primary`, the
  primary link only. Each entry is userinfo's, with `primary` always present (true or
  false) and `linked_at` added. Write the answer over your copy for that `sub`.
- A client that asserts links for no system (Red Book's) is answered too: `403 no_system`
  belongs to asserting a link and to the look-up by ID.
- `active` is false for an account nobody can sign in to (switched off, erased, or a
  sign-up whose address was never confirmed), and for a `sub` Argonauth does not know. An
  erased account keeps its links, so they are still listed. You are asked to look up only
  accounts your site knows (What This Site Tells You): you are told no other `sub`.
- A `sub` Argonauth does not know, or one with no links you may see: `200` with
  `"links": []`. No `sub`, or something that is not one: `400 bad_request`.

Limits, each answered with `429 rate_limited` and `Retry-After` in seconds:

- 1,000 calls a minute per client, look-ups of both kinds and assertions together
  (`ARGONAUTH_LINK_API_CALLS_PER_CLIENT`), and 20 assertions an hour per person per client.
- Your secret is checked as at the token endpoint, with the same counts and the same rule:
  a right one is remembered while in use and never counted; a check from an address that
  has not sent your client a wrong secret is never refused for what other addresses sent.
  A flood of wrong secrets at the token endpoint therefore does not refuse your lookups,
  nor the other way round.
- Only a few secrets are checked at once (`ARGONAUTH_SECRET_HASHING_SLOTS`, 2 of the four
  threads), here and at the token endpoint together, so that a flood of wrong ones cannot
  hold every thread. A check that finds them all busy for half a second is not made and
  not counted: `429` with `Retry-After: 1` (the token endpoint says "Too many client
  secrets are being checked at the moment"). Send the call again. It never happens to a
  secret already remembered as right.
- Calls that fail to authenticate (a wrong secret, a missing or mangled `Authorization`
  header) are also counted against the address they come from: after 60 in a minute
  (`ARGONAUTH_LINK_API_FAILURES_PER_ADDRESS`) that address gets `429` for anything but a
  remembered right secret, until the minute is up. So a misconfigured secret is refused
  within a minute or so of traffic; fix the secret and wait for `Retry-After`, which is
  the seconds left until the count that refused it runs out.
- A local Argonauth multiplies the per-address numbers by `ARGONAUTH_RATE_LIMIT_SCALE`, 30
  in `.env.local.example`, for the browser tests: you will not meet them locally, and may
  in production.
- In production nginx also limits each address, in two separate pools so that a burst of
  look-ups never refuses a sign-in: the token and userinfo endpoints at 10 requests a
  second with a burst of 50 (`ARGONAUTH_NGINX_TOKEN_RATE`, `ARGONAUTH_NGINX_TOKEN_BURST`),
  the Link API at 20 a second with a burst of 400 (`ARGONAUTH_NGINX_LINK_API_RATE`,
  `ARGONAUTH_NGINX_LINK_API_BURST`). nginx's own `429` has no `Retry-After`: wait a second.

The defaults let through GEMP's heaviest use: 300 look-ups a minute, and a few hundred at
once when it checks profiles. All of these are set in Argonauth's `docker/.env`.
`gemp` has no limit on links per person, so `422 over_limit` never comes back for it.
A lookup is one indexed read. The first call with a new secret (and the first after 30
days unused, or after a restore) also pays for a full check of it, about a tenth of a
second; after that the check is remembered.

## Not Built Yet

- The PC Accounts screen (at `/linked/`; called Linked Accounts in the specs) sends people to your app's link page once Argonauth is told
  where it is (`ARGONAUTH_LINK_URL_GEMP` and friends in `docker/.env`). Until then it tells
  them to start from inside your app.
- Unlinking is an admin's act in Argonauth, with a reason. Your app is told that the
  account's links changed (`POST /accounts/<sub>/links`, above) once it has a receiver;
  until then, if your app caches links (Gemp's `player_argonauth`), its admins need to
  clear the same one.
- Changing which link is primary.
- TLHH and CobraCards claims (the legacy verifier). The seeded `tlhh` and `cc` links are
  there so Red Book can build its claims-from-links path now.
