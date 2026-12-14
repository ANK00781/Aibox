"""DOM-scrape provider: delegates to the isolated Playwright browser worker.

The API/orchestrator process stays dependency-free; the heavy Chromium work runs
in a separate container (`browser/`) that exposes ``POST /run``. The worker
receives an adapter (selectors, entry URL), types the prompt, waits for the
answer to settle, and returns the text.

Kept as an explicit, opt-in transport: prefer ``api_replay`` when possible.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

from .. import config
from ..models import LLMRequest, ProviderSpec
from .base import Provider, ProviderError
from .api_replay import load_adapter


class DomScrapeProvider(Provider):
    def __init__(self, spec: ProviderSpec, adapter: dict[str, Any]) -> None:
        super().__init__(spec)
        self.adapter = adapter

    def _run(self, req: LLMRequest) -> dict[str, Any]:
        if not config.BROWSER_WORKER_URL:
            raise ProviderError(
                "browser worker not configured (set AIAGG_BROWSER_WORKER_URL)"
            )
        payload = {
            "adapter": self.adapter,
            "url": self.adapter.get("entry") or self.spec.url,
            "prompt": req.prompt,
            "messages": [m.as_dict() for m in req.messages],
            "timeout": config.REQUEST_TIMEOUT,
        }
        request = urllib.request.Request(
            f"{config.BROWSER_WORKER_URL}/run",
            data=json.dumps(payload).encode("utf-8"),
            headers={"content-type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT + 15) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise ProviderError(f"worker HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"worker unreachable: {exc.reason}") from exc
        except (ConnectionResetError, EOFError) as exc:
            raise ProviderError(
                "browser worker crashed/closed connection (check `docker logs ai-aggregator-browser`)"
            ) from exc
        except Exception as exc:
            if exc.__class__.__name__ == "RemoteDisconnected":
                raise ProviderError(
                    "browser worker crashed/closed connection (check `docker logs ai-aggregator-browser`)"
                ) from exc
            raise ProviderError(f"worker request failed: {exc}") from exc
        if not isinstance(data, dict):
            raise ProviderError("worker returned invalid JSON")
        if not data.get("ok"):
            raise ProviderError(data.get("error") or "worker failed")
        return data

    def complete(self, req: LLMRequest) -> str:
        data = self._run(req)
        text = data.get("text", "")
        if not text:
            raise ProviderError("worker returned empty answer")
        return text

    def stream(self, req: LLMRequest) -> Iterator[str]:
        text = self.complete(req)
        step = 48
        for i in range(0, len(text), step):
            yield text[i : i + step]
