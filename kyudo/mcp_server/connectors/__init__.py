"""Connectors: plain functions that fetch data, in a fixture and a live version.

They know nothing about MCP or agents, which keeps them easy to test. Every result
has the same envelope: {"source_url", "retrieved_at", "mode", "items": [...]},
and every item carries its own "source_url" (that is what provenance points to).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path


class ConnectorError(RuntimeError):
    """A failure with a message that tells the caller what to do next."""


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def envelope(source_url: str, mode: str, items: list[dict]) -> dict:
    return {"source_url": source_url, "retrieved_at": now_iso(), "mode": mode, "items": items}


def fixture_url(path: Path) -> str:
    """Where a fixture-mode result came from (a local file, honestly labelled)."""
    return path.resolve().as_uri()


def matches_all_words(query: str, text: str) -> bool:
    """Fixture search: every query word must appear (like the live APIs' AND search)."""
    text = text.lower()
    return all(word in text for word in query.lower().split())
