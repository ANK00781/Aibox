"""The orchestrator: routes a request and merges provider answers.

``Orchestrator.run`` is a generator of event dicts, which the HTTP server turns
into a Server-Sent Events stream for the GUI:

    route, provider_start, token, provider_done, final, error
"""
from __future__ import annotations

import queue
import threading
import time
from collections import Counter
from collections.abc import Iterator
from typing import Any

from ..models import LLMRequest, Message, ProviderResult
from ..providers.base import Provider
from ..registry import Registry
from .chunker import chunk_text
from .router import classify


def _norm(text: str) -> str:
    return " ".join(text.lower().split())


class Orchestrator:
    def __init__(self, registry: Registry) -> None:
        self.registry = registry

    # -- selection -------------------------------------------------------
    def _spec_tags(self, name: str) -> set[str]:
        for spec in self.registry.specs:
            if spec.name == name:
                return set(spec.tags)
        return set()

    def _rank(self, name: str) -> tuple[int, int, str]:
        tags = self._spec_tags(name)
        spec = next((s for s in self.registry.specs if s.name == name), None)
        is_demo = "demo" in tags or (spec is not None and spec.source == "demo")
        if "unreliable" in tags:
            rank = 2
        elif "fast" in tags:
            rank = 0
        else:
            rank = 1
        # Prefer real providers over demos; demos remain as fallback.
        return (1 if is_demo else 0, rank, name)

    def _select(self, n: int, exclude: frozenset[str] = frozenset()) -> list[Provider]:
        names = [name for name in self.registry.active_names() if name not in exclude]
        real = [name for name in names if self._rank(name)[0] == 0]
        pool = real or names  # prefer real providers; use demos only when none are active
        pool.sort(key=self._rank)
        chosen = pool[: max(1, n)]
        return [self.registry.get(name) for name in chosen if self.registry.get(name)]

    # -- helpers ---------------------------------------------------------
    def _complete_one(self, provider: Provider, req: LLMRequest) -> ProviderResult:
        start = time.perf_counter()
        try:
            text = provider.complete(req)
            return ProviderResult(
                provider=provider.name,
                text=text,
                ok=True,
                latency_ms=(time.perf_counter() - start) * 1000,
            )
        except Exception as exc:  # noqa: BLE001 - report any provider failure
            return ProviderResult(
                provider=provider.name,
                ok=False,
                error=str(exc),
                latency_ms=(time.perf_counter() - start) * 1000,
            )

    def _run_parallel(
        self, providers: list[Provider], req: LLMRequest
    ) -> Iterator[dict[str, Any]]:
        """Run ``complete`` concurrently, yielding events as each finishes."""
        out: "queue.Queue[dict[str, Any]]" = queue.Queue()
        done_sentinel = object()
        total = len(providers)

        def worker(p: Provider) -> None:
            result = self._complete_one(p, req)
            out.put({"type": "provider_done", **result.as_dict()})
            out.put({"type": "_result", "result": result})
            out.put(done_sentinel)

        for provider in providers:
            yield {"type": "provider_start", "provider": provider.name}
            threading.Thread(target=worker, args=(provider,), daemon=True).start()

        finished = 0
        while finished < total:
            try:
                item = out.get(timeout=10)
            except queue.Empty:
                yield {"type": "heartbeat"}
                continue
            if item is done_sentinel:
                finished += 1
                continue
            yield item

    # -- strategies ------------------------------------------------------
    def _single(self, req: LLMRequest, candidates: list[Provider]) -> Iterator[dict[str, Any]]:
        errors: list[str] = []
        for provider in candidates:
            yield {"type": "provider_start", "provider": provider.name}
            started = time.perf_counter()
            q: "queue.Queue[tuple[str, Any]]" = queue.Queue()

            def work(p: Provider = provider) -> None:
                try:
                    for token in p.stream(req):
                        q.put(("token", token))
                    q.put(("ok", None))
                except Exception as exc:  # noqa: BLE001
                    q.put(("err", exc))

            threading.Thread(target=work, daemon=True).start()
            acc: list[str] = []
            failed: Exception | None = None
            done = False
            while not done:
                try:
                    kind, payload = q.get(timeout=10)
                except queue.Empty:
                    yield {"type": "heartbeat", "provider": provider.name}
                    continue
                if kind == "token":
                    acc.append(payload)
                    yield {"type": "token", "provider": provider.name, "text": payload}
                elif kind == "err":
                    failed = payload
                    done = True
                else:
                    done = True

            latency = round((time.perf_counter() - started) * 1000, 1)
            if failed is None:
                text = "".join(acc)
                yield {
                    "type": "provider_done",
                    "provider": provider.name,
                    "ok": True,
                    "text": text,
                    "error": None,
                    "latency_ms": latency,
                }
                yield {"type": "final", "text": text}
                return

            err = str(failed)
            errors.append(f"{provider.name}: {err}")
            yield {
                "type": "provider_done",
                "provider": provider.name,
                "ok": False,
                "text": "".join(acc),
                "error": err,
                "latency_ms": latency,
            }
            if acc:
                yield {"type": "final", "text": "".join(acc), "partial": True}
                return
        detail = "; ".join(errors) if errors else "no providers available"
        yield {"type": "error", "message": f"all providers failed ({detail})"}

    def _race(self, req: LLMRequest, candidates: list[Provider]) -> Iterator[dict[str, Any]]:
        winner: ProviderResult | None = None
        errors: list[str] = []
        for event in self._run_parallel(candidates, req):
            if event["type"] == "_result":
                result = event["result"]
                if result.ok:
                    winner = result
                    break  # first success wins; remaining futures are cancelled
                if result.error:
                    errors.append(f"{result.provider}: {result.error}")
            else:
                yield event
        if winner is None:
            detail = "; ".join(errors) if errors else "no providers available"
            yield {"type": "error", "message": f"all providers failed ({detail})"}
            return
        yield {"type": "token", "provider": winner.provider, "text": winner.text}
        yield {"type": "final", "text": winner.text, "winner": winner.provider}

    def _vote(self, req: LLMRequest, candidates: list[Provider]) -> Iterator[dict[str, Any]]:
        results: list[ProviderResult] = []
        for event in self._run_parallel(candidates, req):
            if event["type"] == "_result":
                results.append(event["result"])
            else:
                yield event
        ok = [r for r in results if r.ok and r.text.strip()]
        if not ok:
            detail = "; ".join(r.error for r in results if r.error) or "no providers available"
            yield {"type": "error", "message": f"all providers failed ({detail})"}
            return
        counts = Counter(_norm(r.text) for r in ok)
        top = counts.most_common(1)[0]
        if top[1] > 1:
            winner = next(r for r in ok if _norm(r.text) == top[0])
            reason = f"majority ({top[1]}/{len(ok)})"
        else:
            winner = max(ok, key=lambda r: len(r.text))
            reason = "longest answer (no majority)"
        yield {
            "type": "token",
            "provider": winner.provider,
            "text": winner.text,
        }
        yield {
            "type": "final",
            "text": winner.text,
            "winner": winner.provider,
            "vote": reason,
        }

    def _map_reduce(
        self, req: LLMRequest, candidates: list[Provider]
    ) -> Iterator[dict[str, Any]]:
        chunks = chunk_text(req.prompt)
        if len(chunks) <= 1:
            yield from self._single(req, candidates)
            return

        partials: list[tuple[str, str]] = []
        for i, chunk in enumerate(chunks):
            provider = candidates[i % len(candidates)]
            yield {
                "type": "provider_start",
                "provider": provider.name,
                "chunk": i + 1,
                "total": len(chunks),
            }
            sub = LLMRequest(
                messages=[
                    Message("system", "Answer only the following excerpt; be concise."),
                    Message("user", chunk),
                ],
                model=req.model,
            )
            result = self._complete_one(provider, sub)
            yield {"type": "provider_done", **result.as_dict()}
            if result.ok and result.text.strip():
                partials.append((provider.name, result.text.strip()))

        if not partials:
            yield {"type": "error", "message": "no chunk produced an answer"}
            return

        joined = "\n\n".join(
            f"[Part {i + 1} from {name}]\n{text}" for i, (name, text) in enumerate(partials)
        )
        synth = candidates[0]
        yield {"type": "provider_start", "provider": synth.name, "synth": True}
        synth_req = LLMRequest(
            messages=[
                Message("system", "Merge these partial answers into one coherent final answer."),
                Message("user", joined),
            ],
            model=req.model,
        )
        started = time.perf_counter()
        acc: list[str] = []
        try:
            for token in synth.stream(synth_req):
                acc.append(token)
                yield {"type": "token", "provider": synth.name, "text": token}
            yield {
                "type": "provider_done",
                "provider": synth.name,
                "ok": True,
                "text": "".join(acc),
                "error": None,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            }
            yield {"type": "final", "text": "".join(acc), "chunks": len(chunks)}
        except Exception as exc:  # noqa: BLE001
            yield {"type": "provider_done", "provider": synth.name, "ok": False, "error": str(exc)}
            yield {"type": "final", "text": joined, "partial": True, "chunks": len(chunks)}

    # -- entrypoint ------------------------------------------------------
    def run(self, req: LLMRequest, strategy: str = "auto") -> Iterator[dict[str, Any]]:
        available = len(self.registry.active())
        route = classify(req, available, strategy)
        if available == 0:
            yield {"type": "error", "message": "no providers available"}
            return

        candidates = self._select(
            available if route.strategy == "single" else max(1, route.fanout)
        )
        if not candidates:
            yield {"type": "error", "message": "no providers selected"}
            return

        yield {
            "type": "route",
            "strategy": route.strategy,
            "reason": route.reason,
            "providers": [p.name for p in candidates],
        }

        try:
            if route.strategy == "race":
                yield from self._race(req, candidates)
            elif route.strategy == "vote":
                yield from self._vote(req, candidates)
            elif route.strategy == "map_reduce":
                yield from self._map_reduce(req, candidates)
            else:
                yield from self._single(req, candidates)
        except Exception as exc:  # noqa: BLE001 - never crash the stream
            yield {"type": "error", "message": f"orchestrator failure: {exc}"}
