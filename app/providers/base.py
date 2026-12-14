"""Provider abstraction: every backend is a streaming chat completion."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator

from ..models import LLMRequest, ProviderSpec


class ProviderError(RuntimeError):
    """Raised when a provider cannot fulfil a request."""


class Provider(ABC):
    def __init__(self, spec: ProviderSpec) -> None:
        self.spec = spec

    @property
    def name(self) -> str:
        return self.spec.name

    @abstractmethod
    def complete(self, req: LLMRequest) -> str:
        """Return the full answer as a string."""

    def stream(self, req: LLMRequest) -> Iterator[str]:
        """Yield answer fragments. Default: one whole-answer chunk."""
        yield self.complete(req)

    def health(self) -> bool:
        return True

    def close(self) -> None:  # pragma: no cover - best effort cleanup
        pass
