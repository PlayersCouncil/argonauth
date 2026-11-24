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

It never looks inside the ID token: claims come from userinfo, fetched with a
token received directly from Argonauth, so no JWT library is needed.

Shortcuts a real app must not copy: one login at a time (state is kept in
globals, not per browser), and the access token is kept in memory to drive
the link form.
"""
import argparse
import base64
import hashlib
import html
import http.client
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
_state = None
_verifier = None
_access_token = None
_id_token = None  # kept only to send back at sign-out (id_token_hint)
_userinfo = None


def call(url, *, data=None, headers=None, method=None):
    """Server-to-server call to Argonauth. Returns (status, parsed JSON)."""
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=15) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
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
            + "<h2>Who this is (the userinfo response)</h2><pre>%s</pre>" % pretty(_userinfo)
            + "<p>An app stores <code>sub</code> and nothing else to identify the person.</p>"
            + LINK_FORM
            + '<p><a href="/login">Sign in again</a> (no prompt = Argonauth session still alive) '
            '&middot; <a href="/logout">Sign out</a></p>',
        )

    def route_get(self):
        global _state, _verifier, _access_token, _id_token, _userinfo
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)

        if url.path == "/":
            self.send_page(
                "Argonauth reference client",
                '<p>Issuer: %s<br>Client: %s</p><p><a href="/login">Sign in with PC Account</a></p>'
                % (html.escape(ISSUER), html.escape(ARGS.client_id)),
            )

        elif url.path == "/login":
            # Step 1: send the browser to Argonauth
            _state = secrets.token_urlsafe(16)
            _verifier = secrets.token_urlsafe(48)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
            params = {
                "response_type": "code",
                "client_id": ARGS.client_id,
                "redirect_uri": REDIRECT_URI,  # must equal a registered address exactly
                "scope": ARGS.scope,
                "state": _state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",  # required; plain is refused
            }
            self.redirect(discovery()["authorization_endpoint"] + "?" + urllib.parse.urlencode(params))

        elif url.path == "/callback":
            if "error" in query:
                self.send_page("Sign-in failed", "<pre>%s</pre>" % pretty(query), 400)
                return
            if not _state or query.get("state", [""])[0] != _state:
                self.send_page("Sign-in failed", "<p>state mismatch</p>", 400)
                return
            _state = None
            # Step 2: swap the one-time code for an access token, server to server
            form = urllib.parse.urlencode({
                "grant_type": "authorization_code",
                "code": query["code"][0],
                "redirect_uri": REDIRECT_URI,
                "code_verifier": _verifier,
            }).encode()
            status, tokens = call(discovery()["token_endpoint"], data=form, headers={"Authorization": basic_auth()})
            if status != 200:
                self.send_page("Sign-in failed", "<p>Token endpoint said %s</p><pre>%s</pre>" % (status, pretty(tokens)), 400)
                return
            _access_token = tokens["access_token"]  # good for ten minutes; there is no refresh token
            _id_token = tokens.get("id_token")
            # Step 3: who is it? Then a real app starts its own session and forgets the token.
            status, _userinfo = call(
                discovery()["userinfo_endpoint"], headers={"Authorization": "Bearer " + _access_token}
            )
            self.signed_in_page()

        elif url.path == "/lookup":
            external_id = urllib.parse.quote(query.get("external_id", [""])[0], safe="")
            status, body = call(f"{ISSUER}/api/v1/links/{external_id}", headers={"Authorization": basic_auth()})
            self.send_page("Link lookup", "<p>HTTP %s</p><pre>%s</pre><p><a href='/'>Back</a></p>" % (status, pretty(body)))

        elif url.path == "/logout":
            # With the ID token as a hint, the PC account's session ends without the person
            # being asked a second time; without it they are asked to confirm.
            params = {"post_logout_redirect_uri": f"http://localhost:{ARGS.port}/", "client_id": ARGS.client_id}
            if _id_token:
                params["id_token_hint"] = _id_token
            _access_token = _id_token = _userinfo = None
            self.redirect(discovery()["end_session_endpoint"] + "?" + urllib.parse.urlencode(params))

        else:
            self.send_page("Not found", "", 404)

    def route_post(self):
        global _userinfo
        if self.path != "/link":
            self.send_page("Not found", "", 404)
            return
        if not _access_token:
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
                "X-Argonauth-User-Token": _access_token,
                "Content-Type": "application/json",
            },
        )
        _, _userinfo = call(discovery()["userinfo_endpoint"], headers={"Authorization": "Bearer " + _access_token})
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
