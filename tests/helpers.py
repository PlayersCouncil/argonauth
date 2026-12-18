import re
from html import unescape

from django.core import mail

PASSWORD = "correct horse battery staple"


def sign_up(client, username="Frodo", email="frodo@example.com", display_name="Frodo Baggins", **extra):
    data = {
        "username": username,
        "email": email,
        "display_name": display_name,
        "password1": PASSWORD,
        "password2": PASSWORD,
        **extra,
    }
    return client.post("/accounts/signup/", data)


def verification_link():
    """The confirmation URL from the most recent email."""
    match = re.search(r"https?://\S+/accounts/confirm-email/\S+", mail.outbox[-1].body)
    assert match, mail.outbox[-1].body
    return match.group(0)


def verify_latest(client):
    url = verification_link()
    response = client.post(url)  # allauth confirms on POST
    assert response.status_code == 302, response.status_code


# --- People ------------------------------------------------------------------

def make_user(username="frodo", display_name="Frodo Baggins", language="en", **extra):
    from allauth.account.models import EmailAddress

    from accounts.models import User

    email = f"{username}@example.com"
    user = User.objects.create_user(
        username=username, email=email, password=PASSWORD, display_name=display_name, language=language, **extra
    )
    EmailAddress.objects.create(user=user, email=email, verified=True, primary=True)
    return user


# --- An app signing someone in ------------------------------------------------

import base64  # noqa: E402
import hashlib  # noqa: E402
import secrets  # noqa: E402
from urllib.parse import parse_qs, urlsplit  # noqa: E402

REDIRECT = "https://app.example/callback"


def make_client(client_id="gemp", system="gemp", visible=None, secret="s3cret", redirect=REDIRECT):
    from oidc.clients import save_client

    if visible is None:
        visible = {"gemp": "all"}
    client, _ = save_client(
        client_id=client_id, name=client_id.title(), redirect_uris=[redirect], system=system,
        visible=visible, secret=secret,
    )
    return client


def basic(client_id="gemp", secret="s3cret"):
    return "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize(browser, client_id="gemp", scope="openid profile email links", redirect=REDIRECT, **overrides):
    """The browser's trip to the authorization endpoint. Returns (response, verifier)."""
    verifier, challenge = pkce()
    params = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect, "scope": scope,
        "state": "st4te", "code_challenge": challenge, "code_challenge_method": "S256",
    }
    params.update(overrides)
    params = {k: v for k, v in params.items() if v is not None}
    return browser.get("/identity/o/authorize", params), verifier


def asked_whose_sign_in(response):
    """Is this the page a browser already signed in is shown ("Sign in to Gemp as Frodo?":
    oidc/views.py, _whose_sign_in)?"""
    return response.status_code == 200 and b'name="argonauth_answer"' in response.content


def answer_whose_sign_in(browser, page, answer="proceed"):
    """Press one of that page's two buttons. Returns the redirect that answers the press."""
    assert asked_whose_sign_in(page), (page.status_code, page.get("Location"), page.content[:300])
    html = page.content.decode()
    action = unescape(re.search(r'<form method="post"\s+action="([^"]+)"', html).group(1))
    account = re.search(r'name="argonauth_account" value="([^"]+)"', html).group(1)
    return browser.post(action, {"argonauth_answer": answer, "argonauth_account": account})


def proceed(browser, page):
    """Through that page by its Proceed button. Returns what the request then answers."""
    pressed = answer_whose_sign_in(browser, page)
    assert pressed.status_code == 302 and pressed["Location"].startswith("/identity/o/authorize?"), pressed
    return browser.get(pressed["Location"])


def code_from(response):
    assert response.status_code == 302, (response.status_code, response.content[:300])
    query = parse_qs(urlsplit(response["Location"]).query)
    assert "code" in query, response["Location"]
    assert query["state"] == ["st4te"]
    return query["code"][0]


def redeem(app, code, verifier, client_id="gemp", secret="s3cret", redirect=REDIRECT, **overrides):
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect, "code_verifier": verifier}
    data.update(overrides)
    data = {k: v for k, v in data.items() if v is not None}
    return app.post("/identity/o/api/token", data, HTTP_AUTHORIZATION=basic(client_id, secret))


def sign_in_app(user, client_id="gemp", scope="openid profile email links"):
    """The whole flow for `user`. Returns the token endpoint's JSON."""
    from django.test import Client as Browser

    browser = Browser()
    browser.force_login(user)
    response, verifier = authorize(browser, client_id=client_id, scope=scope)
    token_response = redeem(Browser(), code_from(response), verifier, client_id=client_id)
    assert token_response.status_code == 200, token_response.content
    return token_response.json()


def userinfo(access_token):
    from django.test import Client as Browser

    return Browser().get("/identity/o/api/userinfo", HTTP_AUTHORIZATION=f"Bearer {access_token}")


# --- A social login, through the stand-in provider -----------------------------

def dummy_login(browser, uid, email, verified=True, process="login", next_url=None):
    """Sign in at the pretend provider as (uid, email). Returns Argonauth's response to it."""
    data = {"process": process}
    if next_url:
        data["next"] = next_url
    response = browser.post("/accounts/dummy/login/", data)
    assert response.status_code == 302, response.status_code
    form = {"username": email, "password": "anything", "id": str(uid)}
    if not verified:
        form["unverified"] = "1"
    return browser.post(response["Location"], form)
