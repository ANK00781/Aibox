"""Shared test helpers: a fake registry of deterministic mock providers."""
from __future__ import annotations

from app.models import ProviderSpec
from app.providers import MockProvider


class FakeRegistry:
    def __init__(self, specs, providers):
        self.specs = specs
        self._providers = {p.name: p for p in providers}
        self._order = [p.name for p in providers]

    def active(self):
        return list(self._providers.values())

    def active_names(self):
        return list(self._order)

    def get(self, name):
        return self._providers.get(name)


def make_registry(names, style="concise", delay=0.0, fail_rate=0.0):
    specs, providers = [], []
    for name in names:
        spec = ProviderSpec(
            name=name,
            transport="mock",
            enabled=True,
            tags=[],
            options={"style": style, "delay": delay, "fail_rate": fail_rate},
        )
        specs.append(spec)
        providers.append(MockProvider(spec))
    return FakeRegistry(specs, providers)
