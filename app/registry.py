"""Provider registry: turns catalog specs into live provider instances."""
from __future__ import annotations

import threading
from typing import Any

from . import catalog, config
from .models import ProviderSpec
from .providers import (
    ApiReplayProvider,
    DomScrapeProvider,
    MockProvider,
    Provider,
    ProviderError,
    load_adapter,
)


class Registry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.specs: list[ProviderSpec] = []
        self.instances: dict[str, Provider] = {}
        self._tag_index: dict[str, list[str]] = {}
        self.reload()

    def reload(self) -> None:
        specs = catalog.load_specs()
        instances: dict[str, Provider] = {}
        for spec in specs:
            if not spec.enabled:
                spec.status = "disabled"
                continue
            try:
                instances[spec.name] = self._build(spec)
                spec.status = "ready"
            except ProviderError as exc:
                spec.options.setdefault("error", str(exc))
                if "browser worker not configured" in str(exc):
                    spec.status = "needs_browser"
                elif "adapter" in str(exc):
                    spec.status = "needs_adapter"
                else:
                    spec.status = "error"
            except Exception as exc:  # noqa: BLE001 - surface anything unexpected
                spec.options.setdefault("error", str(exc))
                spec.status = "error"
        tag_index: dict[str, list[str]] = {}
        for spec in specs:
            for tag in spec.tags:
                tag_index.setdefault(tag, []).append(spec.name)
        with self._lock:
            self.specs = specs
            self.instances = instances
            self._tag_index = tag_index

    def _build(self, spec: ProviderSpec) -> Provider:
        transport = spec.transport
        if transport == "mock":
            return MockProvider(spec)
        if transport == "api_replay":
            if not spec.adapter:
                raise ProviderError(f"{spec.name}: no adapter configured")
            return ApiReplayProvider(spec, load_adapter(spec.adapter))
        if transport == "dom_scrape":
            if not spec.adapter:
                raise ProviderError(f"{spec.name}: no adapter configured")
            if not config.BROWSER_WORKER_URL:
                raise ProviderError("browser worker not configured")
            return DomScrapeProvider(spec, load_adapter(spec.adapter))
        raise ProviderError(f"{spec.name}: unknown transport {transport!r}")

    # -- queries ---------------------------------------------------------
    def active(self) -> list[Provider]:
        with self._lock:
            return list(self.instances.values())

    def active_names(self) -> list[str]:
        with self._lock:
            return list(self.instances.keys())

    def get(self, name: str) -> Provider | None:
        with self._lock:
            return self.instances.get(name)

    def by_tag(self, tag: str) -> list[Provider]:
        with self._lock:
            names = self._tag_index.get(tag, [])
            return [self.instances[n] for n in names if n in self.instances]

    def providers_payload(self) -> dict[str, Any]:
        with self._lock:
            specs = [s.as_dict() for s in self.specs]
            active = list(self.instances.keys())
        return {
            "active": active,
            "count_active": len(active),
            "count_catalog": len(specs),
            "providers": specs,
            "browser_worker": bool(config.BROWSER_WORKER_URL),
        }


_REGISTRY: Registry | None = None
_REG_LOCK = threading.Lock()


def get_registry() -> Registry:
    global _REGISTRY
    with _REG_LOCK:
        if _REGISTRY is None:
            _REGISTRY = Registry()
        return _REGISTRY
