"""Shared data models for the aggregator."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Message:
    role: str
    content: str

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass
class LLMRequest:
    messages: list[Message]
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def prompt(self) -> str:
        """The last user message, used for routing/chunking heuristics."""
        for msg in reversed(self.messages):
            if msg.role == "user":
                return msg.content
        return self.messages[-1].content if self.messages else ""


@dataclass
class ProviderSpec:
    """A catalog or demo provider entry with aggregation metadata."""

    name: str
    url: str = ""
    pricing: str = "Unknown"
    privacy: str = "Unknown"
    color: str = "888888"
    transport: str = "dom_scrape"  # mock | api_replay | dom_scrape
    login_required: bool = True
    adapter: str | None = None
    enabled: bool = False
    tags: list[str] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    source: str = "catalog"  # catalog | demo
    status: str = "unknown"  # ready | disabled | needs_adapter | needs_browser | error

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "pricing": self.pricing,
            "privacy": self.privacy,
            "color": self.color,
            "transport": self.transport,
            "login_required": self.login_required,
            "adapter": self.adapter,
            "enabled": self.enabled,
            "tags": self.tags,
            "options": self.options,
            "source": self.source,
            "status": self.status,
        }


@dataclass
class ProviderResult:
    provider: str
    text: str = ""
    ok: bool = False
    error: str | None = None
    latency_ms: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "text": self.text,
            "ok": self.ok,
            "error": self.error,
            "latency_ms": round(self.latency_ms, 1),
            "meta": self.meta,
        }
