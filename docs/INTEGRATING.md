# Integrating An App With Argonauth

For the instances wiring up Gemp, Red Book, the wiki and the forum. The contract is
`mellon-plan/02-identity-and-linking.md`; this file is how that contract looks on the wire
in this implementation, and how to run an Argonauth to build against.

`client/reference_client.py` is a complete, working integration in about 250 lines of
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
| `gemp-dev` | `gemp-dev-secret` | `http://localhost:17001/gemp-lotr-server/argonauth/callback` | `gemp` | `gemp` (all) |
| `redbook-dev` | `redbook-dev-secret` | `http://localhost:1524/login/callback` | nothing | `tlhh`, `cc` (all), `gemp` (primary only) |
| `reference-client` | `reference-client-secret` | `http://localhost:1632/callback` | `gemp` | `gemp`, `tlhh`, `cc` (all) |

`gemp-dev` may return after sign-out to `http://localhost:17001/gemp-lotr/ng/login`.

The redirect addresses are where each app is thought to run locally (Gemp's from
`APP_PORT=1700${SERVID}` with `SERVID=1` in its `docker/.env`). **If yours differs,
re-register the client**; the address must match character for character, port included:

    docker exec argonauth python manage.py client save gemp-dev --name "Gemp (dev)" --system gemp --visible gemp --redirect-uri http://localhost:17002/gemp-lotr-server/argonauth/callback --post-logout-uri http://localhost:17002/gemp-lotr/ng/login

That keeps the secret. `seed_dev` puts the table above back at the next container start, so
tell the Argonauth instance the right address and it will be changed in the seed.

**An app in a container cannot reach `localhost:1630`.** Its server-to-server calls (token,
userinfo, keys, the Link API) go to the Docker host instead: `http://host.docker.internal:1630`,
which a local Argonauth also answers at (`ARGONAUTH_EXTRA_HOSTS`). The browser still uses
`http://localhost:1630`, and that is the issuer in every token and every address in the
discovery document whichever name it was fetched at: check `iss` against the public address,
and swap the host yourself for the calls your server makes. On the droplets there is no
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
        &state=<random; keep it server-side and check it on return>
        &nonce=<optional; random, comes back inside the ID token>
        &code_challenge=<base64url(sha256(verifier)), no padding>
        &code_challenge_method=S256

- **PKCE with S256 is required of every client.** No challenge, or `plain`, is refused.
- If the person has an Argonauth session they bounce straight back with no page shown.
  Otherwise they sign in (or sign up) first and then bounce back.
- Mistakes in `client_id`, `redirect_uri` or PKCE show an error page on Argonauth and are
  **not** redirected back to you. Other errors come back as `?error=...&state=...`.
- `prompt=login` forces a fresh sign-in; `prompt=none` never shows a page.
- A `nonce`, if you send one, is in the ID token of that sign-in as the `nonce` claim,
  unchanged. None sent, none there.

**2. Swap the code, server to server.**

    POST http://localhost:1630/identity/o/api/token
    Authorization: Basic base64(client_id:client_secret)
    Content-Type: application/x-www-form-urlencoded

    grant_type=authorization_code&code=<code>&redirect_uri=<same address>&code_verifier=<verifier>

    200 {"access_token": "...", "token_type": "Bearer", "expires_in": 600, "scope": "...", "id_token": "..."}

- The code works once, and for 60 seconds. There is **no refresh token**, ever.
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
- `locale` is one of `en`, `fr`, `cs`, `pl`, `pt-br`.
- Reading claims from userinfo means you need no JWT library. The `id_token` is a normal
  signed one (RS256, keys at `/.well-known/jwks.json`) if you would rather verify that;
  it never contains `links`.
- Username, display name and email all change. Overwrite your copies at every login.

**Signing out.** End your own session. To also end the Argonauth session, send the browser to

    GET /identity/o/logout
        ?client_id=<id>                                   required
        &post_logout_redirect_uri=<a registered address>  required to come back; exact match
        &state=<anything>                                 optional; comes back as ?state=
        &id_token_hint=<the ID token>                     optional, and worth sending: see below

- **With `id_token_hint`** (the ID token you were given for the person who is signed in):
  the PC account's session ends at once and the browser comes straight back to you. The
  person already pressed "Log Out" in your app; they are not asked again. An expired ID
  token is fine as a hint, so keep the one from sign-in for the life of your session.
- **Without it**, or with a token that is someone else's, the person is asked once to
  confirm, then sent to your address.
- Someone already signed out is sent straight to your address.
- An address that is not registered for your client is refused on Argonauth's own page.

## The Link API

For Gemp, the wiki and the forum: telling Argonauth "this person just proved they own this
account of mine". Red Book does not use it.

**Gemp: report every account you create for a signed-in Argonauth person**, with proof
`created` (Ketura, 2026-11-20). Gemp alone creates Gemp accounts, with its own checks;
Argonauth only records whose they are. Any limit on how many a person may create is Gemp's.

    POST http://localhost:1630/api/v1/links
    Authorization: Basic base64(client_id:client_secret)      which app is speaking
    X-Argonauth-User-Token: <the person's access token>       which person, proving they are present
    Content-Type: application/json

    {"external_id": "12345", "external_name": "Frodo", "proof": "password"}

- `external_id` is your account's own permanent ID **as a string** (Gemp: `player.id`). Never the name.
- The system is not in the body. It comes from your client's registration.
- The token must be one Argonauth issued **to your client**, and unexpired. In practice:
  run a sign-in (instant if they have a session), then call this within ten minutes.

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
         "primary": true, "sub": "760f5b53-...", "linked_at": "..."}

It answers only for your own system. Not-linked is a `200`, not a `404`.

Limits: 300 calls a minute per client (lookups and assertions together), 20 assertions an
hour per person per client; over either, `429`. There is no limit per address for an app
that authenticates correctly: only wrong client secrets are counted against an address.
`gemp` has no limit on links per person, so `422 over_limit` never comes back for it.
A lookup is one indexed read. The first call from a client in five minutes also pays for
a full check of its secret (about a tenth of a second); after that the check is remembered.

## Not Built Yet

- The PC Accounts screen (at `/linked/`; called Linked Accounts in the specs) sends people to your app's link page once Argonauth is told
  where it is (`ARGONAUTH_LINK_URL_GEMP` and friends in `docker/.env`). Until then it tells
  them to start from inside your app.
- Unlinking is an admin's act in Argonauth, with a reason. Argonauth does not tell your app:
  if your app caches links (Gemp's `player_argonauth`), its admins need to clear the same one.
- Changing which link is primary.
- TLHH and CobraCards claims (the legacy verifier). The seeded `tlhh` and `cc` links are
  there so Red Book can build its claims-from-links path now.
