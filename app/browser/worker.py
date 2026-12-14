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


def _locator_text(locator, ignore: set[str] | None = None) -> str:
    """Best-effort text extraction from the last meaningful match."""
    ignore = ignore or set()
    try:
        texts = locator.all_inner_texts()
    except Exception:  # noqa: BLE001
        texts = []
    # Prefer the last non-empty block; some UIs keep an empty trailing node.
    for text in reversed(texts):
        t = _norm_text(text)
        if t and t not in ignore:
            return t
    try:
        t = _norm_text(locator.last.inner_text(timeout=1500))
        return "" if t in ignore else t
    except Exception:  # noqa: BLE001
        return ""


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def _stable_text(locator, stability_ms: int, deadline: float, ignore: set[str] | None = None) -> str:
    """Poll until the extracted reply text stops changing."""
    last = ""
    last_change = time.time()
    while time.time() < deadline:
        text = _locator_text(locator, ignore=ignore)
        if not text:
            text = last
        if text != last:
            last = text
            last_change = time.time()
        elif text and (time.time() - last_change) * 1000 >= stability_ms:
            return text
        time.sleep(0.25)
    return last


def _first_visible(page, selectors: list[str], timeout_ms: int):
    deadline = time.time() + (timeout_ms / 1000)
    last_err = None
    while time.time() < deadline:
        for sel in selectors:
            try:
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    return sel, loc.first
            except Exception as exc:  # noqa: BLE001
                last_err = exc
        page.wait_for_timeout(250)
    if last_err:
        raise last_err
    raise RuntimeError(f"no visible selector matched: {selectors}")


def _reply_locator(page, selectors: list[str]):
    # Combine selectors; callers use count/text over the union.
    if not selectors:
        selectors = ["[class*=markdown]"]
    return page.locator(", ".join(selectors))


def _page_hint(page) -> str:
    title = ""
    url = ""
    try:
        title = page.title()
    except Exception:
        pass
    try:
        url = page.url
    except Exception:
        pass
    hint = f"url={url} title={title!r}"
    lower = (title + " " + url).lower()
    if any(k in lower for k in ("sign in", "login", "log in", "signin")):
        hint += " (looks like login required)"
    return hint


def _run_prompt(browser, adapter: dict, prompt: str, timeout: float | None = None) -> dict:
    timeout = float(timeout or adapter.get("timeout") or 90)
    entry = adapter.get("entry") or adapter.get("url")
    if not entry:
        return {"ok": False, "error": "adapter missing entry url"}
    default_inputs = ["textarea", "[contenteditable='true']", "[role='textbox']", "input[type='text']"]
    default_sends = ["button[type=submit]", "button[aria-label*='Send']", "button:has-text('Send')"]
    default_replies = ["[class*=markdown]", "[data-message-author-role='assistant']", ".assistant-message", ".message-assistant", "[class*='assistant']"]
    # Use adapter-provided selectors first, then fall back to defaults.
    input_sels = _as_list(adapter.get("input_sel")) + [s for s in default_inputs if s not in _as_list(adapter.get("input_sel"))]
    send_sels = _as_list(adapter.get("send_sel")) + [s for s in default_sends if s not in _as_list(adapter.get("send_sel"))]
    reply_sels = _as_list(adapter.get("reply_sel")) + [s for s in default_replies if s not in _as_list(adapter.get("reply_sel"))]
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
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass

        try:
            _, box = _first_visible(page, input_sels, min(timeout, 20) * 1000)
        except Exception as exc:
            return {"ok": False, "error": f"input selector not found ({input_sels!r}) ({_page_hint(page)}): {exc}"}
        box.click()
        try:
            box.fill(prompt)
        except Exception:
            page.keyboard.insert_text(prompt)

        replies = _reply_locator(page, reply_sels)
        prompt_norm = _norm_text(prompt)
        try:
            before_text = _locator_text(replies, ignore={prompt_norm})
        except Exception:  # noqa: BLE001
            before_text = ""

        sent = False
        for sel in send_sels:
            try:
                btn = page.locator(sel).first
                if btn.count() > 0 and btn.is_visible() and btn.is_enabled():
                    btn.click(timeout=5000)
                    sent = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not sent:
            try:
                box.press("Enter")
            except Exception:
                page.keyboard.press("Enter")

        appear_deadline = time.time() + min(timeout, 35)
        appeared = False
        ignore = {prompt_norm}
        while time.time() < appear_deadline:
            try:
                current = _locator_text(replies, ignore=ignore)
                # New non-empty text that differs from pre-send content counts as a reply.
                if current and current != before_text:
                    appeared = True
                    break
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(300)
        if not appeared:
            return {
                "ok": False,
                "error": f"no reply appeared (selectors {reply_sels!r}, {_page_hint(page)}). Provider may need login/CAPTCHA or selectors need update.",
            }

        text = _stable_text(replies, stability_ms, min(time.time() + 45, time.time() + timeout), ignore=ignore)
        if not text.strip():
            sample = []
            try:
                for t in replies.all_inner_texts()[-5:]:
                    t = _norm_text(t)
                    if t:
                        sample.append(t[:120])
            except Exception:
                pass
            try:
                count = replies.count()
            except Exception:
                count = 0
            return {
                "ok": False,
                "error": f"reply appeared but text was empty ({_page_hint(page)}, matched={count}, sample={sample!r})",
            }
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
