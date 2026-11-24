"""The container's health check (docker-compose.yml): does the app answer?

Asks for the discovery document the way host nginx would, so that the answer is the
real page and not a redirect to https or a refusal of the host name.
"""
import os
import sys
import urllib.request
from urllib.parse import urlsplit

site = urlsplit(os.environ["ARGONAUTH_SITE_URL"])
request = urllib.request.Request(
    "http://127.0.0.1:8000/.well-known/openid-configuration",
    headers={"Host": site.netloc, "X-Forwarded-Proto": site.scheme, "X-Real-IP": "127.0.0.1"},
)
try:
    with urllib.request.urlopen(request, timeout=4) as response:
        sys.exit(0 if response.status == 200 else 1)
except Exception as error:  # noqa: BLE001
    print(f"healthcheck: {error}", file=sys.stderr)
    sys.exit(1)
