"""One-time form on this computer, so secrets never pass through a chat."""

from __future__ import annotations

import html
import secrets
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs


def open_in_browser(url: str) -> None:
    command = "open" if sys.platform == "darwin" else "xdg-open"
    try:
        subprocess.run([command, url], check=False, capture_output=True)
    except OSError:
        pass


def ask(
    title: str,
    intro: str,
    fields: Sequence[tuple[str, str, bool]],
    *,
    validate: Callable[[dict[str, str]], str],
    opener: Callable[[str], None] = open_in_browser,
    timeout_seconds: int = 540,
    finish: Callable[[], tuple[str, str]] | None = None,
) -> None:
    """Serve ``fields`` (name, label, secret) until ``validate`` returns "".

    ``validate`` saves the values and returns an error text to show, or "".
    ``finish`` returns a text and an https link for the closing page.
    """

    token = secrets.token_urlsafe(16)
    done: list[bool] = []

    def page(message: str = "") -> str:
        inputs = "".join(
            f'<p><label>{html.escape(label)}<br><input name="{html.escape(name)}" '
            f'type="{"password" if secret else "text"}" size="60" required '
            'autocomplete="off"></label></p>'
            for name, label, secret in fields
        )
        closing = "<p>Done. You can close this page.</p>"
        if done and finish is not None:
            text, link = (html.escape(value) for value in finish())
            closing = f'<p>{text}</p><p><a href="{link}">{link}</a></p>'
        body = (
            closing
            if done
            else f"<p>{html.escape(intro)}</p><p><b>{html.escape(message)}</b></p>"
            f'<form method="post">{inputs}<button>Save</button></form>'
        )
        return (
            '<!doctype html><meta charset="utf-8"><title>Mundsen Agent</title>'
            '<body style="font-family:sans-serif;max-width:40em;margin:3em auto">'
            f"<h2>{html.escape(title)}</h2>{body}"
        )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def _allowed(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return self.path == f"/{token}" and host in {"127.0.0.1", "localhost"}

        def _send(self, body: str) -> None:
            data = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if not self._allowed():
                return self.send_error(404)
            self._send(page())

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            if not self._allowed() or not 0 < length <= 8192:
                return self.send_error(404)
            raw = parse_qs(self.rfile.read(length).decode("utf-8", "replace"))
            values = {name: raw.get(name, [""])[0].strip() for name, _, _ in fields}
            error = validate(values)
            if not error:
                done.append(True)
            self._send(page(error))

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 1
    url = f"http://127.0.0.1:{server.server_address[1]}/{token}"
    print(f"Open this page on this computer: {url}", flush=True)
    opener(url)
    deadline = time.monotonic() + timeout_seconds
    try:
        while not done and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if not done:
        raise TimeoutError("nothing was submitted in time")
