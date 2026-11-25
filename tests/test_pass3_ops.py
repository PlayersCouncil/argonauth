"""The third pass, operations: the production edge, error mail, the keys, backup and restore,
the privacy page (Q-04, Q-12, Q-13, Q-17, Q-20, Q-21, Q-22 and the Info items with them)."""
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.parse
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
needs_sh = pytest.mark.skipif(shutil.which("sh") is None, reason="the deploy scripts are POSIX shell")


# --- Q-04: what nginx writes to its access log ------------------------------------------------------

def _render_site(root):
    """The site file as deploy/nginx-conf.sh writes it for a checkout at `root`."""
    shutil.copytree(REPO / "deploy", root / "deploy")
    (root / "docker").mkdir()
    (root / "docker" / ".env").write_text("ARGONAUTH_PORT=1\nARGONAUTH_SITE_URL=https://auth.example.test\n")
    return subprocess.run(["sh", str(root / "deploy" / "nginx-conf.sh")], capture_output=True, text=True, check=True).stdout


def _nginx_location(conf, raw_path):
    """Which location nginx serves `raw_path` from, by its documented rules: the path is
    percent-decoded and its slashes and dot segments are normalised first; then an exact (=)
    match wins; then the longest prefix, which stops the search if it is ^~; then the FIRST
    regex in file order (~ case-sensitive, ~* not); else that longest prefix."""
    path = urllib.parse.unquote(raw_path.split("?", 1)[0])
    path = re.sub(r"/+", "/", path)
    parts = []
    for part in path.split("/"):
        if part == "..":
            parts and parts.pop()
        elif part != ".":
            parts.append(part)
    path = "/".join(parts) or "/"
    locations = re.findall(r"^\s*location\s+(=|\^~|~\*?|)\s*(\S+)\s*\{(.*?)^\s*\}", conf, re.M | re.S)
    for mod, pattern, body in locations:
        if mod == "=" and path == pattern:
            return pattern, body
    prefixes = sorted(((len(p), m, p, b) for m, p, b in locations if m in ("", "^~") and path.startswith(p)), reverse=True)
    if prefixes and prefixes[0][1] == "^~":
        return prefixes[0][2], prefixes[0][3]
    for mod, pattern, body in locations:
        if mod.startswith("~") and re.search(pattern, path, re.I if mod == "~*" else 0):
            return pattern, body
    return prefixes[0][2], prefixes[0][3]


SECRET_PATHS = [
    "/accounts/password/reset/key/1-SEKRIT-0123456789abcdef/",
    "/accounts/password/reset/key/1-set-password/",
    "/accounts/confirm-email/MQ:1x:SEKRIT/",
    "/accounts/password/reset/%6bey/1-SEKRIT/",
    "/accounts/password%2Freset%2Fkey/1-SEKRIT/",
    "/accounts/confirm-email%2FSEKRIT/",
    "/Accounts/Password/Reset/Key/1-SEKRIT/",
    "//accounts//password/reset/key/1-SEKRIT/",
    "/accounts/./password/reset/key/1-SEKRIT/",
    "/accounts/x/../confirm-email/SEKRIT/",
]
SIGN_OUT_PATHS = [
    "/identity/o/logout?id_token_hint=SEKRIT",
    "/identity/o/%6cogout?id_token_hint=SEKRIT",
    "/identity/o/logout/?id_token_hint=SEKRIT",
    "/identity/o/logout%3Fid_token_hint=SEKRIT",
    "/identity/o/LOGOUT?id_token_hint=SEKRIT",
]


@pytest.mark.parametrize("path", SECRET_PATHS)
def test_by_nginxs_rules_every_spelling_of_a_secret_link_is_logged_blank(tmp_path, path):
    pattern, body = _nginx_location(_render_site(tmp_path / "argonauth"), path)
    assert "_secret_link" in body and "limit_req zone=argonauth_entrance" in body, f"{path} goes to {pattern}"


@pytest.mark.parametrize("path", SIGN_OUT_PATHS)
def test_by_nginxs_rules_every_spelling_of_the_sign_out_address_is_logged_without_its_query(tmp_path, path):
    pattern, body = _nginx_location(_render_site(tmp_path / "argonauth"), path)
    assert "_no_query" in body, f"{path} goes to {pattern}"


@pytest.mark.parametrize("path, zone", [
    ("/accounts/login/", "entrance"), ("/accounts/login/code/confirm/", "entrance"), ("/accounts/signup/", "entrance"),
    ("/accounts/password/reset/", "entrance"), ("/accounts/connect-existing/", "entrance"),
    ("/accounts/reauthenticate/", "entrance"), ("/accounts/reauthenticate/code/", "entrance"),
    ("/accounts/reauthenticate/code/confirm/", "entrance"), ("/accounts/2fa/authenticate/", "entrance"),
    ("/accounts/password/reset/done/", "general"), ("/accounts/email/", "general"),
    ("/admin/accounts/user/1/change-username/", "general"), ("/admin/accounts/user/1/replace-email/", "general"),
    ("/admin/accounts/user/1/remove-login/", "general"),
    ("/identity/o/api/token", "token"), ("/api/v1/links/x", "link_api"),
])
def test_every_other_address_keeps_its_limit_and_its_ordinary_log_line(tmp_path, path, zone):
    pattern, body = _nginx_location(_render_site(tmp_path / "argonauth"), path)
    assert f"zone=argonauth_{zone} " in body, f"{path} goes to {pattern}"
    assert "access_log" not in body


@pytest.mark.skipif(shutil.which("nginx") is None, reason="needs nginx")
def test_real_nginx_writes_no_secret_to_its_access_log(tmp_path):
    """The same, run through nginx itself: the rendered file behind a plain listener, with nothing
    behind it (a 502 is logged like any other answer)."""
    site = _render_site(tmp_path / "argonauth")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (tmp_path / "snippets").mkdir()
    (tmp_path / "snippets" / "ssl-example.org.conf").write_text(f"listen 127.0.0.1:{port};\n")
    (tmp_path / "snippets" / "proxy.conf").write_text("")
    log = tmp_path / "access.log"
    (tmp_path / "site.conf").write_text(site.replace("/var/log/nginx/access.log", str(log)))
    temp = " ".join(f"{kind}_temp_path {tmp_path}/t;" for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
    (tmp_path / "nginx.conf").write_text(
        f"pid {tmp_path}/nginx.pid; error_log {tmp_path}/error.log; worker_processes 1;\n"
        f"events {{ worker_connections 64; }}\n"
        f"http {{ access_log {log}; {temp}\n"
        f"  map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}\n"
        f"  include {tmp_path}/site.conf; }}\n"
    )
    nginx = ["nginx", "-p", str(tmp_path), "-c", str(tmp_path / "nginx.conf")]
    subprocess.run([*nginx, "-t"], check=True, capture_output=True)
    subprocess.run(nginx, check=True, capture_output=True)
    try:
        for path in SECRET_PATHS + SIGN_OUT_PATHS + ["/accounts/login/?next=/kept"]:
            with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                conn.sendall(f"GET {path} HTTP/1.1\r\nHost: auth.example.test\r\nConnection: close\r\n\r\n".encode())
                while conn.recv(4096):
                    pass
        for _ in range(50):
            if log.exists() and log.read_text().count("\n") >= len(SECRET_PATHS + SIGN_OUT_PATHS) + 1:
                break
            time.sleep(0.05)
    finally:
        subprocess.run([*nginx, "-s", "stop"], capture_output=True)
    written = log.read_text()
    assert written.count("(a secret link)") == len(SECRET_PATHS)
    assert written.count("/identity/o/logout (query not logged)") == len(SIGN_OUT_PATHS)
    assert "SEKRIT" not in written and "/accounts/login/?next=/kept" in written
