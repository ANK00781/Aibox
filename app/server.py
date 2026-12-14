"""Zero-dependency HTTP server + SSE API + static GUI.

Uses only the Python standard library so it runs with no pip installs. Heavy
browser work is delegated to the separate Playwright worker.
"""
from __future__ import annotations

import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import config
from .models import LLMRequest, Message
from .orchestrator import Orchestrator, STRATEGIES
from .registry import get_registry


def _json_bytes(obj: object) -> bytes:
    return json.dumps(obj).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "AIAggregator/0.1"
    protocol_version = "HTTP/1.1"

    # -- low level helpers ----------------------------------------------
    def _send_json(self, obj: object, status: int = 200) -> None:
        body = _json_bytes(obj)
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, body: bytes, ctype: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _cors(self) -> None:
        self.send_header("access-control-allow-origin", "*")
        self.send_header("access-control-allow-headers", "content-type")
        self.send_header("access-control-allow-methods", "GET, POST, OPTIONS")

    def _read_body(self) -> bytes:
        length = int(self.headers.get("content-length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def log_message(self, fmt: str, *args) -> None:  # concise logging
        print(f"[http] {self.address_string()} {fmt % args}")

    # -- routing ---------------------------------------------------------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors()
        self.send_header("content-length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json(
                {
                    "ok": True,
                    "strategies": list(STRATEGIES),
                    "active": get_registry().active_names(),
                }
            )
            return
        if path == "/api/providers":
            self._send_json(get_registry().providers_payload())
            return
        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/chat":
            self._handle_chat()
            return
        if path == "/api/providers/reload":
            get_registry().reload()
            self._send_json({"ok": True, **get_registry().providers_payload()})
            return
        self._send_json({"error": "not found"}, status=404)

    # -- static ----------------------------------------------------------
    def _serve_static(self, path: str) -> None:
        if path in ("/", ""):
            path = "/index.html"
        rel = path.lstrip("/")
        # Allow both /static/foo.js and /foo.js
        if rel.startswith("static/"):
            rel = rel[len("static/") :]
        if not rel or ".." in rel.split("/"):
            self._send_json({"error": "bad path"}, status=400)
            return
        target = (config.STATIC_DIR / rel).resolve()
        try:
            target.relative_to(config.STATIC_DIR.resolve())
        except ValueError:
            self._send_json({"error": "bad path"}, status=400)
            return
        if not target.is_file():
            self._send_json({"error": "not found"}, status=404)
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript",):
            ctype += "; charset=utf-8"
        self._send_bytes(target.read_bytes(), ctype)

    # -- chat / SSE ------------------------------------------------------
    def _handle_chat(self) -> None:
        try:
            payload = json.loads(self._read_body() or b"{}")
        except json.JSONDecodeError:
            self._send_json({"error": "invalid JSON body"}, status=400)
            return

        raw_messages = payload.get("messages")
        if raw_messages:
            messages = [
                Message(str(m.get("role", "user")), str(m.get("content", "")))
                for m in raw_messages
                if isinstance(m, dict)
            ]
        else:
            prompt = str(payload.get("prompt", "")).strip()
            if not prompt:
                self._send_json({"error": "prompt is required"}, status=400)
                return
            messages = [Message("user", prompt)]

        req = LLMRequest(messages=messages, model=payload.get("model"))
        strategy = str(payload.get("strategy", "auto"))

        self.send_response(200)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.send_header("x-accel-buffering", "no")
        self._cors()
        self.end_headers()

        orchestrator = Orchestrator(get_registry())
        try:
            self.wfile.write(b"retry: 3000\n\n")
            self.wfile.flush()
            for event in orchestrator.run(req, strategy):
                if event.get("type", "").startswith("_"):
                    continue
                chunk = f"data: {json.dumps(event)}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()
            self.wfile.write(b"event: end\ndata: {}\n\n")
            self.wfile.flush()
            self.close_connection = True
        except (BrokenPipeError, ConnectionResetError):
            return  # client went away


def serve(host: str = config.HOST, port: int = config.PORT) -> None:
    registry = get_registry()
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    print(f"[ai-aggregator] active providers: {registry.active_names()}")
    print(f"[ai-aggregator] browser worker: {config.BROWSER_WORKER_URL or '(none)'}")
    print(f"[ai-aggregator] listening on http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[ai-aggregator] shutting down")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve()
