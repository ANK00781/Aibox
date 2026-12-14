#!/usr/bin/env python3
"""Refresh the bundled provider catalog from AI Hub Config Data.

The bundled snapshot lives in app/data/ai_services_list.json. Running this keeps
it current. The catalog is data only; it is not code from the upstream project.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

URL = "https://raw.githubusercontent.com/SilentCoderHere/aihub-config-data/main/ai_services_list.json"
TARGET = Path(__file__).resolve().parent.parent / "app" / "data" / "ai_services_list.json"


def main() -> int:
    print(f"fetching {URL}")
    try:
        with urllib.request.urlopen(URL, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"failed: {exc}", file=sys.stderr)
        return 1

    if "ai_services" not in raw:
        print("unexpected payload (no ai_services)", file=sys.stderr)
        return 1

    raw.setdefault("source", "https://github.com/SilentCoderHere/aihub-config-data")
    raw.setdefault(
        "license_note",
        "Provider catalog data sourced from AI Hub Config Data "
        "(https://github.com/SilentCoderHere/aihub-config-data). Catalog data is "
        "reused as a data input only; app code is independent.",
    )

    TARGET.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(raw['ai_services'])} services to {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
