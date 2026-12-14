"""Request routing: decide single vs. fan-out strategies."""
from __future__ import annotations

from dataclasses import dataclass

from .. import config
from ..models import LLMRequest
from .chunker import needs_chunking

STRATEGIES = ("auto", "single", "race", "vote", "map_reduce")

_MULTI_HINTS = (
    "compare",
    "best answer",
    "consensus",
    "all providers",
    "vote",
    "double check",
    "multiple models",
    "cross-check",
)


@dataclass
class Route:
    strategy: str
    reason: str
    fanout: int


def classify(req: LLMRequest, available: int, requested: str = "auto") -> Route:
    requested = (requested or "auto").lower()
    if available <= 0:
        return Route("single", "no providers available", 0)

    if requested in ("single", "race", "vote", "map_reduce"):
        fanout = (
            min(available, config.FANOUT)
            if requested in ("race", "vote", "map_reduce")
            else 1
        )
        return Route(requested, f"explicitly requested {requested}", fanout)

    prompt = req.prompt
    low = prompt.lower()

    if available >= 2 and needs_chunking(prompt):
        return Route(
            "map_reduce",
            f"prompt is {len(prompt)} chars (> {config.CHUNK_CHARS})",
            min(available, config.FANOUT),
        )

    if available >= 2 and any(hint in low for hint in _MULTI_HINTS):
        return Route(
            "vote",
            "prompt asks for comparison/consensus",
            min(available, config.FANOUT),
        )

    return Route("single", "default fast path", 1)
