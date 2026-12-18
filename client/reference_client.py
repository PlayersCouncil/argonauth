#!/usr/bin/env python3
"""The reference Argonauth client: the smallest correct app integration.

Stands in for a PC app (Gemp, Red Book, ...). It signs a person in with
Argonauth, shows exactly what an app is told about them, and can assert a
link the way Gemp will. Standard library only; read it top to bottom.

    python client/reference_client.py
    then open http://localhost:1632

Defaults match the client that `seed_dev` registers in a local Argonauth
(docs/INTEGRATING.md). What a real app does the same way:

  1. /login     send the browser to Argonauth, with state and a PKCE challenge
  2. /callback  swap the code for an access token, server to server
  3.            read who it is from the userinfo endpoint, start the app's own session

and, for a person it already has a session for:

     /renew     the same trip with prompt=none: nobody is shown or asked anything. For
                a fresh token for the Link API, or a look at whether the person is still
                signed in. /login from a browser already signed in at Argonauth asks
                "Sign in to <this app> as <them>?" first; /renew never does.

It never looks inside the ID token: claims come from userinfo, fetched with a
token received directly from Argonauth, so no JWT library is needed.

`state` and the PKCE verifier belong to the BROWSER that started the sign-in: they are
kept in that browser's own session here (a cookie naming a server-side record), and the
callback is honoured only for the browser that holds them. An app that keeps them
anywhere shared (a global, "the latest login") can be made to finish somebody else's
sign-in in a victim's browser: the victim is then signed in as the attacker, and
whatever they connect (their Gemp account, say) is connected to the attacker's PC
account. A real app uses its framework's session for this.

Shortcut a real app must not copy: the access token is kept (in that same session) to
drive the link form. A real app uses it once and forgets it.
"""
import argparse
import base64
import hashlib
import html
import http.client
import http.cookies
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

parser = argparse.ArgumentParser(description="Argonauth reference client")
parser.add_argument("--issuer", default="http://localhost:1630")
parser.add_argument("--client-id", default="reference-client")
parser.add_argument("--secret", default="reference-client-secret")
parser.add_argument("--port", type=int, default=1632)
parser.add_argument("--scope", default="openid profile email links")
ARGS = parser.parse_args()

ISSUER = ARGS.issuer.rstrip("/")
REDIRECT_URI = f"http://localhost:{ARGS.port}/callback"

_config = None
# One record per browser, found by the cookie below. In it: "state" and "verifier" while a
# sign-in is under way; then "access_token", "id_token" (kept only to send back at
# sign-out, as id_token_hint) and "userinfo".
SESSIONS = {}
COOKIE = "reference_client_session"


def call(url, *, data=None, headers=None, method=None):
    """Server-to-server call to Argonauth. Returns (status, parsed JSON)."""
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=15) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            # Busy: not looked at, so the same request is good a moment later (docs/INTEGRATING.md, step 2)
            if e.code == 429 and e.headers.get("Retry-After") == "1" and attempt < 4:
                e.read()
                time.sleep(1)
                continue
            body = e.read().decode(errors="replace")
            try:
                return e.code, json.loads(body)
            except ValueError:
                return e.code, {"raw": body[:2000]}
        except (ConnectionError, http.client.RemoteDisconnected):
            # Docker Desktop accepts the socket and hangs up while the container is still starting
            if attempt == 4:
                raise
            print("client: Argonauth dropped the connection, retrying...")
            time.sleep(2)


def discovery():
    """Argonauth's self-description: where its endpoints are."""
    global _config
    if _config is None:
        status, _config = call(ISSUER + "/.well-known/openid-configuration")
        if status != 200:
            raise RuntimeError(f"discovery failed: {status} {_config}")
    return _config


def basic_auth():
    return "Basic " + base64.b64encode(f"{ARGS.client_id}:{ARGS.secret}".encode()).decode()


def pretty(value):
    return html.escape(json.dumps(value, indent=2, ensure_ascii=False))


def page(title, body):
    return (
        "<!doctype html><meta charset=utf-8><title>%s</title>"
        "<style>body{font:15px system-ui;max-width:820px;margin:2em auto;padding:0 1em}"
        "pre{background:#f3f0e8;padding:1em;overflow:auto;white-space:pre-wrap}"
        "input{font:inherit;padding:.3em}</style><h1>%s</h1>%s" % (title, title, body)
    ).encode()


LINK_FORM = """
<h2>Assert a link (what Gemp does after checking a Gemp password)</h2>
<form method="post" action="/link">
  Gemp player ID <input name="external_id" value="900100" size="8">
  name <input name="external_name" value="Strider" size="12">
  proof <select name="proof"><option>password<option>session<option>created<option>email<option>admin</select>
  <button>POST /api/v1/links</button>
</form>
<form method="get" action="/lookup">
  Gemp player ID <input name="external_id" value="900001" size="8">
  <button>GET /api/v1/links/{id}</button>
</form>
"""


class Handler(BaseHTTPRequestHandler):
    def session(self):
        """This browser's own record, started (with a new cookie) if it has none."""
        cookies = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        key = cookies[COOKIE].value if COOKIE in cookies else None
        if key not in SESSIONS:
            key = secrets.token_urlsafe(32)
            SESSIONS[key] = {}
            # Lax: sent when Argonauth redirects the browser back here, not on other sites' requests
            self.new_cookie = f"{COOKIE}={key}; Path=/; HttpOnly; SameSite=Lax"
        return SESSIONS[key]

    def end_headers(self):
        if getattr(self, "new_cookie", None):
            self.send_header("Set-Cookie", self.new_cookie)
            self.new_cookie = None
        super().end_headers()

    def send_page(self, title, body, status=200):
        data = page(title, body)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, url):
        self.send_response(302)
        self.send_header("Location", url)
        self.end_headers()

    def do_GET(self):
        self.handle_safely(self.route_get)

    def do_POST(self):
        self.handle_safely(self.route_post)

    def handle_safely(self, route):
        try:
            route()
        except Exception as e:  # show the failure in the browser, not just the console
            self.send_page("Client error", "<pre>%s</pre>" % html.escape("%s: %s" % (type(e).__name__, e)), 500)
            raise

    def signed_in_page(self, extra=""):
        self.send_page(
            "Signed in",
            extra
            + "<h2>Who this is (the userinfo response)</h2><pre>%s</pre>" % pretty(self.session().get("userinfo"))
            + "<p>An app stores <code>sub</code> and nothing else to identify the person.</p>"
            + LINK_FORM
            + '<p><a href="/renew">Renew</a> (prompt=none: nothing shown, a new token for the same person) '
            '&middot; <a href="/login">Sign in again</a> (asked whose sign-in it is, while the Argonauth session is alive) '
            '&middot; <a href="/logout">Sign out</a></p>',
        )

    def route_get(self):
        mine = self.session()
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)

        if url.path == "/":
            self.send_page(
                "Argonauth reference client",
                '<p>Issuer: %s<br>Client: %s</p><p><a href="/login">Sign in with PC Account</a></p>'
                % (html.escape(ISSUER), html.escape(ARGS.client_id)),
            )

        elif url.path in ("/login", "/renew"):
            # Step 1: send the browser to Argonauth. state and the verifier stay with this browser.
            mine["state"] = secrets.token_urlsafe(16)
            mine["verifier"] = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(mine["verifier"].encode()).digest()).decode().rstrip("=")
            params = {
                "response_type": "code",
                "client_id": ARGS.client_id,
                "redirect_uri": REDIRECT_URI,  # must equal a registered address exactly
                "scope": ARGS.scope,
                "state": mine["state"],
                "code_challenge": challenge,
                "code_challenge_method": "S256",  # required; plain is refused
            }
            # /renew, for the person this session already has: no page is shown at Argonauth,
            # not even "Sign in to this app as them?". It answers error=login_required when
            # nobody is signed in there, and it may come back as SOMEBODY ELSE (another person
            # has signed in at Argonauth in this browser since): the callback compares `sub`.
            mine.pop("renewing", None)
            if url.path == "/renew" and mine.get("userinfo"):
                params["prompt"] = "none"
                mine["renewing"] = mine["userinfo"].get("sub")
            self.redirect(discovery()["authorization_endpoint"] + "?" + urllib.parse.urlencode(params))

        elif url.path == "/callback":
            if "error" in query:
                # login_required answers /renew when nobody is signed in at Argonauth any more:
                # an ordinary sign-in is the way on
                self.send_page(
                    "Sign-in failed", '<pre>%s</pre><p><a href="/login">Sign in with PC Account</a></p>' % pretty(query), 400
                )
                return
            # Only the browser that started this sign-in may finish it
            state = mine.pop("state", None)
            if not state or not secrets.compare_digest(query.get("state", [""])[0], state):
                # Not necessarily an attack: someone who registered on the way in and confirmed
                # their address in another browser arrives here from that one. Offer a fresh
                # sign-in, never a dead end (docs/INTEGRATING.md)
                self.send_page(
                    "Sign-in failed",
                    '<p>state mismatch: this browser did not start that sign-in</p><p><a href="/login">Sign in again</a></p>',
                    400,
                )
                return
            # Step 2: swap the one-time code for an access token, server to server
            form = urllib.parse.urlencode({
                "grant_type": "authorization_code",
                "code": query["code"][0],
                "redirect_uri": REDIRECT_URI,
                "code_verifier": mine.pop("verifier"),
            }).encode()
            status, tokens = call(discovery()["token_endpoint"], data=form, headers={"Authorization": basic_auth()})
            if status != 200:
                self.send_page("Sign-in failed", "<p>Token endpoint said %s</p><pre>%s</pre>" % (status, pretty(tokens)), 400)
                return
            mine["access_token"] = tokens["access_token"]  # good for ten minutes; there is no refresh token
            mine["id_token"] = tokens.get("id_token")
            # Step 3: who is it? Then a real app starts its own session and forgets the token.
            # The person is whoever `sub` says. Never look for an existing local account by
            # the username or email in this answer: both can change hands (docs/INTEGRATING.md).
            status, mine["userinfo"] = call(
                discovery()["userinfo_endpoint"], headers={"Authorization": "Bearer " + mine["access_token"]}
            )
            # After /renew: the same person? A real app that finds another `sub` here ends the
            # session it had and starts one for this person, or asks; it never carries on as before.
            renewing = mine.pop("renewing", None)
            if renewing and (mine["userinfo"] or {}).get("sub") != renewing:
                self.signed_in_page("<p><strong>A different person from the one this session was for.</strong></p>")
                return
            self.signed_in_page()

        elif url.path == "/lookup":
            external_id = urllib.parse.quote(query.get("external_id", [""])[0], safe="")
            status, body = call(f"{ISSUER}/api/v1/links/{external_id}", headers={"Authorization": basic_auth()})
            self.send_page("Link lookup", "<p>HTTP %s</p><pre>%s</pre><p><a href='/'>Back</a></p>" % (status, pretty(body)))

        elif url.path == "/logout":
            # With the ID token as a hint, the PC account's session ends without the person
            # being asked a second time; without it they are asked to confirm.
            params = {"post_logout_redirect_uri": f"http://localhost:{ARGS.port}/", "client_id": ARGS.client_id}
            if mine.get("id_token"):
                params["id_token_hint"] = mine["id_token"]
            mine.clear()
            self.redirect(discovery()["end_session_endpoint"] + "?" + urllib.parse.urlencode(params))

        else:
            self.send_page("Not found", "", 404)

    def route_post(self):
        mine = self.session()
        if self.path != "/link":
            self.send_page("Not found", "", 404)
            return
        if not mine.get("access_token"):
            self.send_page("Not signed in", '<p><a href="/login">Sign in first</a></p>', 400)
            return
        form = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
        body = {k: form.get(k, [""])[0] for k in ("external_id", "external_name", "proof")}
        # Two credentials: the app's own (Basic) and the person's (their access token).
        # The system is not sent: Argonauth knows which system this client speaks for.
        status, answer = call(
            ISSUER + "/api/v1/links",
            data=json.dumps(body).encode(),
            headers={
                "Authorization": basic_auth(),
                "X-Argonauth-User-Token": mine["access_token"],
                "Content-Type": "application/json",
            },
        )
        _, mine["userinfo"] = call(discovery()["userinfo_endpoint"], headers={"Authorization": "Bearer " + mine["access_token"]})
        self.signed_in_page(
            "<h2>Link API answered HTTP %s</h2><pre>%s</pre>"
            "<p>201 created &middot; 200 already this person's &middot; 409 someone else's &middot; "
            "403 proof not allowed &middot; 422 over the limit &middot; 401 token expired</p>" % (status, pretty(answer))
        )

    def log_message(self, fmt, *args):
        print("client:", fmt % args)


if __name__ == "__main__":
    print(f"Argonauth reference client on http://localhost:{ARGS.port}  (issuer {ISSUER})")
    HTTPServer(("127.0.0.1", ARGS.port), Handler).serve_forever()
