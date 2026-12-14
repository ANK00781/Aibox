"""Provider catalog loading and enrichment.

The raw catalog is the AI Hub ``ai_services_list.json`` snapshot (a flat list of
[name, url, pricing, privacy, color] rows). We keep that file untouched and add
our own automation metadata in ``providers.enriched.json`` keyed by provider name.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import config
from .models import ProviderSpec

_COLUMNS = ("name", "url", "pricing", "privacy", "color")


def _read_json(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def load_raw_catalog(path: Path | None = None) -> dict[str, Any]:
    return _read_json(path or config.CATALOG_FILE)


def load_enrichment(path: Path | None = None) -> dict[str, Any]:
    path = path or config.ENRICHED_FILE
    if not path.exists():
        return {"defaults": {}, "providers": {}, "demo_providers": []}
    return _read_json(path)


def raw_rows_to_specs(raw: dict[str, Any]) -> list[ProviderSpec]:
    specs: list[ProviderSpec] = []
    for row in raw.get("ai_services", []):
        if isinstance(row, dict):
            data = {k: row.get(k) for k in _COLUMNS}
        else:
            data = dict(zip(_COLUMNS, row))
        if not data.get("name"):
            continue
        specs.append(
            ProviderSpec(
                name=str(data["name"]),
                url=str(data.get("url") or ""),
                pricing=str(data.get("pricing") or "Unknown"),
                privacy=str(data.get("privacy") or "Unknown"),
                color=str(data.get("color") or "888888").lstrip("#") or "888888",
                source="catalog",
                enabled=config.DEFAULT_CATALOG_ENABLED,
            )
        )
    return specs


def _apply(spec: ProviderSpec, overrides: dict[str, Any]) -> ProviderSpec:
    fields = {
        "url",
        "pricing",
        "privacy",
        "color",
        "transport",
        "login_required",
        "adapter",
        "enabled",
        "tags",
        "options",
        "source",
    }
    clean = {k: v for k, v in overrides.items() if k in fields}
    return replace(spec, **clean)


def load_specs(
    catalog_path: Path | None = None,
    enrichment_path: Path | None = None,
) -> list[ProviderSpec]:
    """Merge catalog rows with enrichment and append demo providers."""
    raw = load_raw_catalog(catalog_path)
    enrichment = load_enrichment(enrichment_path)
    defaults = enrichment.get("defaults", {})
    overrides = enrichment.get("providers", {})

    specs: list[ProviderSpec] = []
    for spec in raw_rows_to_specs(raw):
        if isinstance(defaults, dict) and defaults:
            spec = _apply(spec, defaults)
        if spec.name in overrides:
            spec = _apply(spec, overrides[spec.name])
        specs.append(spec)

    for demo in enrichment.get("demo_providers", []):
        name = demo.get("name")
        if not name or config.DISABLE_DEMOS:
            continue
        specs.append(
            ProviderSpec(
                name=str(name),
                url=str(demo.get("url", "")),
                pricing=str(demo.get("pricing", "Free")),
                privacy=str(demo.get("privacy", "Privacy focused")),
                color=str(demo.get("color", "4F9CF9")).lstrip("#") or "4F9CF9",
                transport=str(demo.get("transport", "mock")),
                login_required=bool(demo.get("login_required", False)),
                adapter=demo.get("adapter"),
                enabled=bool(demo.get("enabled", True)),
                tags=list(demo.get("tags", ["demo"])),
                options=dict(demo.get("options", {})),
                source="demo",
            )
        )
    return specs
