"""Infer an ``api_replay`` adapter from an HTTP Archive (HAR) capture.

Workflow
--------
1. In Chrome/Firefox DevTools, send one message to the AI site, then
   "Save all as HAR with content".
2. ``python scripts/har_to_adapter.py capture.har --name MyProvider``
3. The best chat request is turned into an adapter JSON + an enrichment snippet.

The inference is heuristic but conservative: it scores POST requests that carry
a conversation body, detects SSE vs JSON responses, and walks the response JSON
to guess the streaming ``delta_path`` / ``text_path``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

# Headers that are volatile, hop-by-hop, or secrets. Dropped by default.
_DROP_HEADERS = {
    "host",
    "content-length",
    "connection",
    "accept-encoding",
    "cookie",
    "authorization",
    "x-api-key",
    "proxy-authorization",
}
_DROP_PREFIXES = ("sec-", "sec-ch-", "x-client-data", "cf-", ":")
_AUTH_HEADERS = {"cookie", "authorization", "x-api-key"}

_BODY_KEYS = ("messages", "prompt", "contents", "input", "query", "message")


@dataclass
class Candidate:
    entry: dict[str, Any]
    score: int
    reason: list[str]


# -- small helpers -------------------------------------------------------
def _headers_to_dict(headers: list[dict[str, Any]] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in headers or []:
        name = str(h.get("name", "")).strip()
        if name:
            out[name] = str(h.get("value", ""))
    return out


def _clean_headers(headers: dict[str, str], keep_auth: bool = False) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for name, value in headers.items():
        low = name.lower()
        if low in _DROP_HEADERS and not (keep_auth and low in _AUTH_HEADERS):
            continue
        if any(low.startswith(p) for p in _DROP_PREFIXES):
            continue
        cleaned[name] = value
    return cleaned


def _try_json(text: str | None) -> Any | None:
    if not text:
        return None
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def flatten(obj: Any, prefix: str = "") -> dict[str, str]:
    """Flatten a JSON value into ``{dotted.path: string}`` for string leaves."""
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            out.update(flatten(value, path))
    elif isinstance(obj, list):
        for idx, value in enumerate(obj):
            path = f"{prefix}.{idx}" if prefix else str(idx)
            out.update(flatten(value, path))
    elif isinstance(obj, str):
        out[prefix] = obj
    return out


def _path_score(path: str) -> int:
    p = path.lower()
    score = 0
    if "delta" in p:
        score += 5
    if "content" in p:
        score += 4
    if ".text" in p or p.endswith("text"):
        score += 3
    if "token" in p:
        score += 2
    if "choices" in p or "candidates" in p:
        score += 2
    if "message" in p:
        score += 1
    if "error" in p or "usage" in p or "id" in p.split(".")[-1]:
        score -= 3
    return score


# -- response parsing ----------------------------------------------------
def extract_json_events(text: str | None) -> list[dict[str, Any]]:
    """Pull JSON objects from an SSE stream or newline-delimited JSON body."""
    if not text:
        return []
    events: list[dict[str, Any]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("data:"):
            line = line[len("data:"):].strip()
        if not line or line in ("[DONE]", "DONE"):
            continue
        if not line.startswith("{"):
            continue
        obj = _try_json(line)
        if isinstance(obj, dict):
            events.append(obj)
    return events


def infer_stream_path(events: list[dict[str, Any]]) -> str | None:
    """Find the JSON path whose string value changes across streamed events."""
    if not events:
        return None
    flat = [flatten(e) for e in events]
    common = set(flat[0].keys())
    for f in flat[1:]:
        common &= set(f.keys())

    best: tuple[int, int, str] | None = None
    for path in common:
        values = [f.get(path, "") for f in flat]
        if not any(v for v in values):
            continue
        if len(set(values)) <= 1 and len(events) > 1:
            continue  # constant -> metadata, not the streamed answer
        score = _path_score(path)
        if best is None or (score, len("".join(values))) > (best[0], best[1]):
            best = (score, len("".join(values)), path)
    if best:
        return best[2]

    # Single-event fallback: best-scoring string leaf.
    leaves = flatten(events[0])
    if not leaves:
        return None
    return max(leaves.items(), key=lambda kv: (_path_score(kv[0]), len(kv[1])))[0]


def infer_text_path(obj: Any) -> str | None:
    """Pick the most likely answer field from a full JSON response."""
    leaves = flatten(obj)
    if not leaves:
        return None
    strings = {k: v for k, v in leaves.items() if v.strip()}
    if not strings:
        return None
    return max(strings.items(), key=lambda kv: (_path_score(kv[0]), len(kv[1])))[0]


def _is_sse(entry: dict[str, Any], text: str | None) -> bool:
    ctype = str(entry.get("response", {}).get("content", {}).get("mimeType", "")).lower()
    if "event-stream" in ctype:
        return True
    if text and "data:" in text and len(extract_json_events(text)) >= 1:
        return True
    return False


# -- candidate selection -------------------------------------------------
def score_entry(entry: dict[str, Any]) -> Candidate:
    req = entry.get("request", {})
    method = str(req.get("method", "GET")).upper()
    url = str(req.get("url", ""))
    post = req.get("postData") or {}
    body_text = post.get("text") if isinstance(post, dict) else None
    body = _try_json(body_text)
    resp = entry.get("response", {})
    resp_text = resp.get("content", {}).get("text")

    score = 0
    reason: list[str] = []

    if method not in ("POST", "PUT", "PATCH"):
        return Candidate(entry, -1, ["not a write request"])

    if isinstance(body, dict):
        hits = [k for k in _BODY_KEYS if k in body]
        if hits:
            score += 5
            reason.append(f"body has conversation keys {hits}")
    if body_text and not body:
        return Candidate(entry, 0, ["body is not JSON"])

    if _is_sse(entry, resp_text):
        score += 3
        reason.append("streaming (SSE) response")
    else:
        robj = _try_json(resp_text)
        if isinstance(robj, dict) and any(
            k in flatten(robj).keys() for k in ("choices", "content", "completion")
        ):
            score += 2
            reason.append("JSON completion response")

    low = url.lower()
    if any(word in low for word in ("chat", "completion", "generate", "conversation", "ask", "message")):
        score += 2
        reason.append("chat-like URL")
    return Candidate(entry, score, reason)


def find_candidates(har: dict[str, Any], url_filter: str | None = None) -> list[Candidate]:
    entries = har.get("log", {}).get("entries", []) or []
    candidates: list[Candidate] = []
    for entry in entries:
        url = str(entry.get("request", {}).get("url", ""))
        if url_filter and url_filter.lower() not in url.lower():
            continue
        cand = score_entry(entry)
        if cand.score > 0:
            candidates.append(cand)
    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


# -- adapter construction ------------------------------------------------
def _templatize_body(body: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    notes: list[str] = []
    out = json.loads(json.dumps(body))  # deep copy
    if "messages" in out:
        out["messages"] = "{{messages}}"
    elif "prompt" in out:
        out["prompt"] = "{{prompt}}"
    elif "input" in out:
        out["input"] = "{{prompt}}"
        notes.append("left 'input' as a prompt placeholder; verify its schema")
    elif "contents" in out:
        notes.append(
            "'contents' schema (e.g. Gemini) cannot be templated generically; "
            "replace its text parts with {{prompt}} manually"
        )
    if "stream" in out:
        out["stream"] = True
        notes.append("forced 'stream': true")
    return out, notes


def _slugify(name: str, url: str) -> str:
    base = name or re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-") or "provider"


def build_adapter(
    entry: dict[str, Any],
    name: str | None = None,
    keep_auth: bool = False,
) -> dict[str, Any]:
    req = entry.get("request", {})
    url = str(req.get("url", ""))
    method = str(req.get("method", "POST")).upper()
    headers = _clean_headers(_headers_to_dict(req.get("headers")), keep_auth=keep_auth)

    raw_body = _try_json((req.get("postData") or {}).get("text"))
    notes: list[str] = []

    request_cfg: dict[str, Any] = {"url": url, "method": method, "headers": headers}
    if isinstance(raw_body, dict):
        body, body_notes = _templatize_body(raw_body)
        notes.extend(body_notes)
        request_cfg["body"] = body

    resp = entry.get("response", {})
    resp_text = resp.get("content", {}).get("text")
    ctype = str(resp.get("content", {}).get("mimeType", "")).lower()

    response_cfg: dict[str, Any]
    if _is_sse(entry, resp_text):
        events = extract_json_events(resp_text)
        delta_path = infer_stream_path(events) or "choices.0.delta.content"
        if not events:
            notes.append("response body missing; verify delta_path manually")
        request_cfg["stream"] = True
        response_cfg = {
            "mode": "sse",
            "delta_path": delta_path,
            "done_marker": "[DONE]",
        }
    else:
        robj = _try_json(resp_text)
        text_path = infer_text_path(robj) if robj is not None else None
        if not text_path:
            text_path = "choices.0.message.content"
            notes.append("could not infer text_path; verify manually")
        response_cfg = {"mode": "json", "text_path": text_path}

    if keep_auth:
        notes.append("auth headers/cookies retained; they expire and are sensitive")

    return {
        "name": name or _slugify("", url),
        "transport": "api_replay",
        "request": request_cfg,
        "response": response_cfg,
        "_meta": {
            "source_url": url,
            "response_mime": ctype,
            "kept_auth": keep_auth,
            "notes": notes,
        },
    }


def adapter_from_har(
    har: dict[str, Any],
    name: str | None = None,
    index: int = 0,
    url_filter: str | None = None,
    keep_auth: bool = False,
) -> tuple[dict[str, Any], Candidate]:
    candidates = find_candidates(har, url_filter=url_filter)
    if not candidates:
        raise ValueError("no chat-like requests found in HAR")
    if index < 0 or index >= len(candidates):
        raise IndexError(f"index {index} out of range (0..{len(candidates) - 1})")
    chosen = candidates[index]
    adapter = build_adapter(chosen.entry, name=name, keep_auth=keep_auth)
    adapter["_meta"]["score"] = chosen.score
    adapter["_meta"]["reasons"] = chosen.reason
    return adapter, chosen


def enrichment_snippet(adapter: dict[str, Any], adapter_file: str) -> dict[str, Any]:
    return {
        adapter["name"]: {
            "transport": "api_replay",
            "adapter": adapter_file,
            "enabled": True,
            "login_required": True,
            "tags": ["captured"],
        }
    }
