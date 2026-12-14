"""Deterministic mock provider used for demos and tests.

It needs no network and always produces a stream, which lets the whole pipeline
(router -> orchestrator -> SSE -> GUI) be exercised without any real backend.
"""
from __future__ import annotations

import hashlib
import random
import re
import time
from collections.abc import Iterator

from ..models import LLMRequest, ProviderSpec
from .base import Provider, ProviderError


def _sentences(prompt: str, style: str) -> list[str]:
    topic = re.sub(r"\s+", " ", prompt).strip() or "your request"
    if len(topic) > 220:
        topic = topic[:217] + "..."
    if style == "verbose":
        return [
            f"[{style}] Here is a detailed take on: {topic}.",
            "I will break this into structure, evidence, and a short summary.",
            "Point one covers the core idea; point two covers trade-offs; point three recommends a path.",
            "In summary, the approach is sound provided you handle failures gracefully.",
        ]
    if style == "reasoning":
        return [
            f"[{style}] Let's reason about: {topic}.",
            "Step 1: clarify the goal.",
            "Step 2: enumerate options and constraints.",
            "Step 3: pick the option with the best expected value, then test it.",
        ]
    return [
        f"[{style}] Short answer for: {topic}.",
        "It works if you isolate failures and cap concurrency.",
    ]


class MockProvider(Provider):
    def __init__(self, spec: ProviderSpec) -> None:
        super().__init__(spec)
        opts = spec.options or {}
        self.style = str(opts.get("style", "concise"))
        self.delay = float(opts.get("delay", 0.01))
        self.fail_rate = float(opts.get("fail_rate", 0.0))
        self._seed = int(hashlib.sha256(spec.name.encode()).hexdigest(), 16) % (2**32)

    def _maybe_fail(self) -> None:
        if self.fail_rate <= 0:
            return
        rng = random.Random(self._seed ^ hash(time.time()))
        if rng.random() < self.fail_rate:
            raise ProviderError(f"{self.name}: simulated upstream failure")

    def complete(self, req: LLMRequest) -> str:
        self._maybe_fail()
        return " ".join(_sentences(req.prompt, self.style))

    def stream(self, req: LLMRequest) -> Iterator[str]:
        self._maybe_fail()
        for sentence in _sentences(req.prompt, self.style):
            for token in re.findall(r"\S+\s*", sentence):
                if self.delay:
                    time.sleep(self.delay)
                yield token
