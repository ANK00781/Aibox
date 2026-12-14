"""Generic HTTP "API replay" provider.

Most web AI frontends call an HTTP endpoint. Once you capture that request
(URL, headers, body) you can replay it here instead of scraping the DOM, which is
far more reliable. One adapter JSON file describes a provider; no code per site.

Adapter schema (see app/adapters/example.api.json)::

    {
      "request": {
        "url": "https://api.example.com/chat",
        "method": "POST",
        "headers": {"content-type": "application/json"},
        "body": {"messages": "{{messages}}", "stream": true},
        "stream": true
      },
      "response": {
        "mode": "sse",                 // or "json"
        "delta_path": "choices.0.delta.content",
        "text_path": "choices.0.message.content",
        "done_marker": "[DONE]"
      }
    }
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .. import config
from ..models import LLMRequest, ProviderSpec
from .base import Provider, ProviderError


def _get_path(obj: Any, path: str | None) -> Any:
    if not path:
        return obj
    cur = obj
    for part in path.split("."):
        if part == "":
            continue
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def _fill(value: Any, req: LLMRequest) -> Any:
    if isinstance(value, dict):
        return {k: _fill(v, req) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, req) for v in value]
    if isinstance(value, str):
        if value == "{{messages}}":
            return [m.as_dict() for m in req.messages]
        if value == "{{prompt}}":
            return req.prompt
        if value == "{{model}}":
            return req.model or ""
        return (
            value.replace("{{prompt}}", req.prompt)
            .replace("{{model}}", req.model or "")
        )
    return value


def load_adapter(filename: str) -> dict[str, Any]:
    path = Path(filename)
    if not path.is_absolute():
        path = config.ADAPTERS_DIR / filename
    if not path.exists():
        raise ProviderError(f"adapter not found: {path}")
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


class ApiReplayProvider(Provider):
    def __init__(self, spec: ProviderSpec, adapter: dict[str, Any]) -> None:
        super().__init__(spec)
        self.adapter = adapter
        self.request_cfg = adapter.get("request", {})
        self.response_cfg = adapter.get("response", {})

    def _build_request(self, req: LLMRequest) -> urllib.request.Request:
        url = self.request_cfg.get("url")
        if not url:
            raise ProviderError("adapter missing request.url")
        method = str(self.request_cfg.get("method", "POST")).upper()
        headers = {
            "user-agent": "ai-aggregator/0.1",
            **{str(k): str(v) for k, v in self.request_cfg.get("headers", {}).items()},
        }
        body = _fill(self.request_cfg.get("body"), req)
        data = None
        if body is not None and method not in ("GET", "HEAD"):
            data = json.dumps(body).encode("utf-8")
            headers.setdefault("content-type", "application/json")
        return urllib.request.Request(url, data=data, headers=headers, method=method)

    def _open(self, req: LLMRequest):
        request = self._build_request(req)
        try:
            return urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise ProviderError(f"HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"network error: {exc.reason}") from exc

    def stream(self, req: LLMRequest) -> Iterator[str]:
        mode = str(self.response_cfg.get("mode", "json")).lower()
        stream_requested = bool(self.request_cfg.get("stream", mode == "sse"))
        if mode != "sse" or not stream_requested:
            yield self.complete(req)
            return

        delta_path = self.response_cfg.get("delta_path", "choices.0.delta.content")
        done_marker = str(self.response_cfg.get("done_marker", "[DONE]"))
        resp = self._open(req)
        try:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                payload = line[len("data:"):].strip()
                if payload == done_marker:
                    break
                try:
                    obj = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                piece = _get_path(obj, delta_path)
                if piece:
                    yield str(piece)
        finally:
            resp.close()

    def complete(self, req: LLMRequest) -> str:
        mode = str(self.response_cfg.get("mode", "json")).lower()
        if mode == "sse":
            return "".join(self.stream(req))
        resp = self._open(req)
        try:
            body = resp.read().decode("utf-8", "replace")
        finally:
            resp.close()
        try:
            obj = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"invalid JSON response: {body[:200]}") from exc
        text_path = self.response_cfg.get("text_path")
        text = _get_path(obj, text_path) if text_path else obj
        if not isinstance(text, str):
            raise ProviderError(f"could not extract text at path {text_path!r}")
        return text
