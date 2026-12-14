"""Hexagonal browser worker (Playwright / Chromium).

Runs in its own container and exposes a tiny HTTP API:

    GET  /health -> {"ok": true}
    POST /run    -> {"ok": true, "text": "..."} or {"ok": false, "error": "..."}

The main app never imports Playwright; it just calls this worker for the
``dom_scrape`` transport. Playwright's sync API is bound to the thread that
started it, so all browser work is dispatched to a single dedicated owner thread.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEADLESS = os.environ.get("AIAGG_HEADLESS", "1") != "0"
WORKER_HOST = os.environ.get("AIAGG_WORKER_HOST", "0.0.0.0")
WORKER_PORT = int(os.environ.get("AIAGG_WORKER_PORT", "8090"))

_jobs: "queue.Queue[tuple[dict, float, queue.Queue]]" = queue.Queue()
_started = threading.Event()
_busy = threading.Lock()
_worker_error: str | None = None

_DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
"""


def _ensure_browser(playwright, browser):
    if browser is not None and browser.is_connected():
        return playwright, browser
    if playwright is None:
        from playwright.sync_api import sync_playwright  # imported lazily

        playwright = sync_playwright().start()
    browser = playwright.chromium.launch(
        headless=HEADLESS,
        args=[
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
        ],
    )
    return playwright, browser


def _norm_text(text: str) -> str:
    return "\n".join(line.rstrip() for line in (text or "").replace("\r", "").split("\n")).strip()


def _locator_text(locator) -> str:
    """Best-effort text extraction from the last meaningful match."""
    try:
        texts = locator.all_inner_texts()
    except Exception:  # noqa: BLE001
        texts = []
    # Prefer the last non-empty block; some UIs keep an empty trailing node.
    for text in reversed(texts):
        t = _norm_text(text)
        if t:
            return t
    try:
        return _norm_text(locator.last.inner_text(timeout=1500))
    except Exception:  # noqa: BLE001
        return ""


def _stable_text(locator, stability_ms: int, deadline: float) -> str:
    """Poll until the extracted reply text stops changing."""
    last = ""
    last_change = time.time()
    while time.time() < deadline:
        text = _locator_text(locator)
        if not text:
            text = last
        if text != last:
            last = text
            last_change = time.time()
        elif text and (time.time() - last_change) * 1000 >= stability_ms:
            return text
        time.sleep(0.25)
    return last


def _run_prompt(browser, adapter: dict, prompt: str, timeout: float | None = None) -> dict:
    timeout = float(timeout or adapter.get("timeout") or 90)
    entry = adapter.get("entry") or adapter.get("url")
    if not entry:
        return {"ok": False, "error": "adapter missing entry url"}
    input_sel = adapter.get("input_sel", "textarea")
    send_sel = adapter.get("send_sel", "button[type=submit]")
    reply_sel = adapter.get("reply_sel", "[class*=markdown]")
    stability_ms = int(adapter.get("stability_ms", 1200))

    context = None
    try:
        context = browser.new_context(
            user_agent=adapter.get("user_agent", _DEFAULT_UA),
            viewport={"width": 1366, "height": 900},
            locale="en-US",
        )
        context.add_init_script(_STEALTH_JS)
        page = context.new_page()
        page.goto(entry, wait_until="domcontentloaded", timeout=timeout * 1000)

        try:
            box = page.wait_for_selector(input_sel, timeout=min(timeout, 20) * 1000)
        except Exception as exc:
            title = ""
            try:
                title = page.title()
            except Exception:
                pass
            return {"ok": False, "error": f"input selector not found ({input_sel}) on {page.url} title={title!r}: {exc}"}
        box.click()
        box.fill(prompt)

        try:
            before = page.locator(reply_sel).count()
        except Exception:  # noqa: BLE001
            before = 0

        if send_sel:
            try:
                page.click(send_sel, timeout=5000)
            except Exception:  # noqa: BLE001 - fall back to Enter
                box.press("Enter")
        else:
            box.press("Enter")

        # Wait until a new reply node appears.
        appear_deadline = time.time() + min(timeout, 35)
        appeared = False
        while time.time() < appear_deadline:
            try:
                if page.locator(reply_sel).count() > before:
                    appeared = True
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.3)
        if not appeared:
            title = ""
            try:
                title = page.title()
            except Exception:
                pass
            return {
                "ok": False,
                "error": f"no reply appeared (selector {reply_sel!r}, url={page.url}, title={title!r}). Provider may need login/CAPTCHA or selectors need update.",
            }

        text = _stable_text(page.locator(reply_sel), stability_ms, min(time.time() + 45, time.time() + timeout))
        if not text.strip():
            title = ""
            try:
                title = page.title()
            except Exception:
                pass
            return {"ok": False, "error": f"reply appeared but text was empty (url={page.url}, title={title!r})"}
        return {"ok": True, "text": text.strip(), "adapter": adapter.get("name")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:  # noqa: BLE001
                pass


def _owner_loop() -> None:
    global _worker_error
    playwright = None
    browser = None
    _started.set()
    while True:
        adapter, prompt, timeout, reply_q = _jobs.get()
        try:
            playwright, browser = _ensure_browser(playwright, browser)
            result = _run_prompt(browser, adapter, prompt, timeout)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            result = {"ok": False, "error": f"worker: {exc}"}
            try:
                if browser is not None:
                    browser.close()
            except Exception:
                pass
            browser = None
        try:
            reply_q.put(result)
        except Exception:
            pass


def run_prompt(adapter: dict, prompt: str, timeout: float | None = None) -> dict:
    if not _started.is_set():
        return {"ok": False, "error": "browser worker not started"}
    if not _busy.acquire(blocking=False):
        return {"ok": False, "error": "browser worker busy (another provider is still running)"}
    reply_q: "queue.Queue[dict]" = queue.Queue(maxsize=1)
    _jobs.put((adapter, prompt, timeout, reply_q))
    wait = float(timeout or adapter.get("timeout") or 90) + 30
    try:
        return reply_q.get(timeout=wait)
    except queue.Empty:
        return {"ok": False, "error": "browser worker timed out"}
    finally:
        _busy.release()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(f"[worker] {fmt % args}")

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            info = {"ok": True, "headless": HEADLESS, "started": _started.is_set()}
            try:
                import playwright  # noqa: F401
                info["playwright"] = True
            except Exception as exc:
                info["playwright"] = False
                info["playwright_error"] = str(exc)
            self._json(info)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        if self.path != "/run":
            self._json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("content-length", "0") or "0")
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json({"ok": False, "error": "invalid JSON"}, 400)
            return
        adapter = payload.get("adapter") or {}
        prompt = payload.get("prompt", "")
        result = run_prompt(adapter, prompt, payload.get("timeout"))
        self._json(result)


def serve():
    print(f"[worker] headless={HEADLESS} listening on {WORKER_HOST}:{WORKER_PORT}")
    owner = threading.Thread(target=_owner_loop, name="browser-owner", daemon=True)
    owner.start()
    _started.wait(timeout=5)
    httpd = ThreadingHTTPServer((WORKER_HOST, WORKER_PORT), Handler)
    httpd.daemon_threads = True
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve()
