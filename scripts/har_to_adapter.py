#!/usr/bin/env python3
"""Convert a DevTools HAR capture into an ``api_replay`` adapter JSON.

Usage::

    # 1) DevTools > Network > send a test message > "Save all as HAR with content"
    python scripts/har_to_adapter.py capture.har --list
    python scripts/har_to_adapter.py capture.har --name Deepseek --index 0

Writes ``app/adapters/<slug>.json`` and prints the matching enrichment snippet.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.capture.har_infer import (  # noqa: E402
    adapter_from_har,
    enrichment_snippet,
    find_candidates,
)


def _load(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("har", type=Path, help="HAR file exported from DevTools")
    ap.add_argument("--name", help="provider name (defaults from host)")
    ap.add_argument("--out", type=Path, help="output adapter path")
    ap.add_argument("--index", type=int, default=0, help="candidate index (default 0 = best)")
    ap.add_argument("--url-filter", help="only consider URLs containing this substring")
    ap.add_argument("--keep-auth", action="store_true", help="keep cookie/authorization headers")
    ap.add_argument("--list", action="store_true", help="only list candidate requests")
    ap.add_argument("--print-only", action="store_true", help="print adapter, do not write")
    args = ap.parse_args(argv)

    if not args.har.exists():
        print(f"HAR not found: {args.har}", file=sys.stderr)
        return 1
    har = _load(args.har)

    if args.list:
        candidates = find_candidates(har, url_filter=args.url_filter)
        if not candidates:
            print("no chat-like requests found", file=sys.stderr)
            return 1
        for i, c in enumerate(candidates):
            url = c.entry.get("request", {}).get("url", "")
            print(f"[{i}] score={c.score:>2}  {url}")
            print(f"      why: {', '.join(c.reason)}")
        return 0

    try:
        adapter, chosen = adapter_from_har(
            har,
            name=args.name,
            index=args.index,
            url_filter=args.url_filter,
            keep_auth=args.keep_auth,
        )
    except (ValueError, IndexError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    slug = adapter["name"]
    out = args.out or (config.ADAPTERS_DIR / f"{slug}.json")
    adapter["name"] = slug

    if not args.print_only:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(adapter, indent=2) + "\n", encoding="utf-8")
        print(f"wrote adapter: {out}")

    print("\n--- adapter ---")
    print(json.dumps(adapter, indent=2))
    print("\n--- enrichment (paste into app/data/providers.enriched.json -> providers) ---")
    print(json.dumps(enrichment_snippet(adapter, out.name), indent=2))

    notes = adapter.get("_meta", {}).get("notes") or []
    if notes:
        print("\n--- notes ---")
        for note in notes:
            print(f" - {note}")
    print(f"\nchosen request: {chosen.entry.get('request', {}).get('url', '')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
