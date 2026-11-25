"""A stand-in for one of the Council's other sites: a real HTTP server on a free port of this
machine, in a thread of the test process, so that what the notice tests see is what goes
over the wire and what a misbehaving site can do to the sender (accounts/notices.py).

    with Receiver() as gemp:
        settings.NOTIFY_RECEIVERS = {"gemp": gemp.config()}
        gemp.answer = 503                       # every call, or
        gemp.answer = lambda kind: ...          # per kind ("account", "disabled", ...)
        gemp.calls  -> [Call(path, kind, headers, body, at)]

What it can answer, besides a status:
    ("trickle", every)       the answer's first line itself, one byte every `every` seconds
    ("body", n)              200 and an n-byte body
    ("gzip", data)           200 and `data` as a gzip body (gzip_bomb(n): one that unpacks to n bytes)
    ("never",)               reads the call and says nothing, until the caller hangs up
    ("redirect", url)        a 307 to `url`
`body_bytes_sent` counts what of a body the caller let it send."""
import gzip
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KINDS = ("disabled", "erased", "signed-out", "password", "links")
SECRET = "n" * 64


@dataclass
class Call:
    path: str
    kind: str
    headers: dict
    body: str
    at: float

    @property
    def sub(self):
        return self.path.split("/accounts/", 1)[1].split("/")[0]


def kind_of(path):
    last = path.rstrip("/").rsplit("/", 1)[-1]
    return last if last in KINDS else "account"


class Receiver:
    def __init__(self, answer=200, secret=SECRET, base="/api/argonauth/v1"):
        self.answer, self.secret, self.calls, self.body_bytes_sent = answer, secret, [], 0
        self._closing = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                kind = kind_of(self.path)
                outer.calls.append(Call(self.path, kind, dict(self.headers.items()), body.decode("utf-8", "replace"), time.monotonic()))
                how = outer.answer(kind) if callable(outer.answer) else outer.answer
                self.close_connection = True
                try:
                    outer._answer(self, how)
                except OSError:  # the caller hung up, as a bounded caller does
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}{base}"

    def _answer(self, handler, how):
        out = handler.wfile
        if isinstance(how, int):
            handler.send_response(how)
            handler.send_header("Content-Length", "2")
            handler.end_headers()
            out.write(b"{}")
            return
        what = how[0]
        if what == "redirect":
            handler.send_response(307)
            handler.send_header("Location", how[1])
            handler.send_header("Content-Length", "0")
            handler.end_headers()
        elif what in ("body", "gzip"):
            payload = how[1] if what == "gzip" else b""
            handler.send_response(200)
            handler.send_header("Content-Length", str(how[1] if what == "body" else len(payload)))
            if what == "gzip":
                handler.send_header("Content-Encoding", "gzip")
            handler.end_headers()
            if what == "gzip":
                for start in range(0, len(payload), 65536):
                    out.write(payload[start:start + 65536])
                    self.body_bytes_sent += len(payload[start:start + 65536])
                return
            chunk = b"x" * 65536
            while self.body_bytes_sent < how[1]:
                out.write(chunk)
                self.body_bytes_sent += len(chunk)
        elif what == "trickle":
            for byte in b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n":
                if self._closing.wait(how[1]):
                    return
                out.write(bytes([byte]))
                out.flush()
        elif what == "never":
            self._closing.wait(60)

    def config(self):
        return {"url": self.url, "secret": self.secret}

    def kinds(self):
        return [call.kind for call in self.calls]

    def paths(self):
        """Each call's path after /accounts/: "<sub>" or "<sub>/<kind>"."""
        return [call.path.split("/accounts/", 1)[1] for call in self.calls]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._closing.set()
        self.server.shutdown()
        self.server.server_close()


def gzip_bomb(unpacked):
    """A small gzip body that unpacks to `unpacked` bytes. Made before a measurement starts."""
    return ("gzip", gzip.compress(b"\0" * unpacked, compresslevel=9))


def closed_port():
    """An address nothing listens at: a call there is refused at once."""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}/api"
