"""Text chunking for map-reduce over long prompts."""
from __future__ import annotations

from .. import config


def chunk_text(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    size = size or config.CHUNK_CHARS
    overlap = overlap if overlap is not None else config.CHUNK_OVERLAP
    text = text.strip()
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    start = 0
    step = max(1, size - overlap)
    while start < len(text):
        chunk = text[start : start + size].strip()
        if chunk:
            chunks.append(chunk)
        if start + size >= len(text):
            break
        start += step
    return chunks


def needs_chunking(text: str, size: int | None = None) -> bool:
    return len(text) > (size or config.CHUNK_CHARS)
