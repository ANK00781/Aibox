#!/usr/bin/env python3
"""Record a provider session and auto-generate an ``api_replay`` adapter.

Requires Playwright (available in the browser container). It opens a real
browser with HAR recording enabled, lets you send one test message, then converts
the capture into an adapter.

Run inside the browser image::

    docker compose run --rm browser python scripts/capture.py \\
        --url https://chat.example.com/ --name MyProvider

or locally if Playwright is installed::

    python scripts/capture.py --url https://chat.example.com/ --name MyProvider
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.capture.har_infer import adapter_from_har, enrichment_snippet  # noqa: E402


def _record(url: str, har_path: Path, headless: bool, seconds: int | None) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "Playwright is not installed. Either run this inside the browser "
            "container (`docker compose run --rm browser ...`) or install it:\n"
            "  pip install playwright && playwright install chromium",
            file=sys.stderr,
        )
        raise SystemExit(2)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            record_har_path=str(har_path),
            record_har_content="embed",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        print(f"\nBrowser open at {url}.")
        print("Send ONE test message, wait for the answer, then return here.")
        try:
            if seconds:
                print(f"Auto-closing in {seconds}s (or press Enter)…")
                page.wait_for_timeout(seconds * 1000)
            else:
                input("Press Enter here to stop recording… ")
        finally:
            context.close()  # flushes the HAR file
            browser.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--url", required=True, help="provider chat URL to open")
    ap.add_argument("--name", help="provider name (defaults from host)")
    ap.add_argument("--har", type=Path, default=Path("capture.har"), help="HAR output path")
    ap.add_argument("--out", type=Path, help="adapter output path")
    ap.add_argument("--headless", action="store_true", help="run without a visible window")
    ap.add_argument("--seconds", type=int, help="auto-stop after N seconds instead of waiting for Enter")
    ap.add_argument("--keep-auth", action="store_true", help="keep cookie/authorization headers")
    ap.add_argument("--index", type=int, default=0, help="candidate index (default 0 = best)")
    args = ap.parse_args(argv)

    _record(args.url, args.har, args.headless, args.seconds)

    if not args.har.exists():
        print(f"HAR was not written: {args.har}", file=sys.stderr)
        return 1

    har = json.loads(args.har.read_text(encoding="utf-8"))
    try:
        adapter, _ = adapter_from_har(
            har, name=args.name, index=args.index, keep_auth=args.keep_auth
        )
    except (ValueError, IndexError) as exc:
        print(f"could not build adapter: {exc}", file=sys.stderr)
        return 1

    out = args.out or (config.ADAPTERS_DIR / f"{adapter['name']}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(adapter, indent=2) + "\n", encoding="utf-8")
    print(f"\nwrote adapter: {out}")
    print(json.dumps(adapter, indent=2))
    print("\n--- enrichment snippet ---")
    print(json.dumps(enrichment_snippet(adapter, out.name), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
