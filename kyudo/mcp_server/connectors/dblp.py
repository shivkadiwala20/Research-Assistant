"""DBLP publication search via its public JSON API (no key needed)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from kyudo.mcp_server.connectors import (
    ConnectorError,
    envelope,
    fixture_url,
    matches_all_words,
)

API_URL = "https://dblp.org/search/publ/api"


def _hits_to_items(data: dict) -> list[dict]:
    hits = data.get("result", {}).get("hits", {}).get("hit", []) or []
    items = []
    for hit in hits:
        info = hit.get("info", {})
        authors = (info.get("authors") or {}).get("author", [])
        if isinstance(authors, dict):  # DBLP returns an object when there is one author
            authors = [authors]
        items.append(
            {
                "title": info.get("title", "").rstrip("."),
                "authors": [a.get("text", "") for a in authors],
                "venue": info.get("venue", ""),
                "year": info.get("year", ""),
                "source_url": info.get("url", ""),
            }
        )
    return items


def search_fixture(fixtures_dir: Path, query: str, max_results: int) -> dict:
    path = fixtures_dir / "dblp.json"
    items = [
        i
        for i in _hits_to_items(json.loads(path.read_text()))
        if matches_all_words(query, i["title"])
    ]
    return envelope(fixture_url(path), "fixtures", items[:max_results])


def search_live(query: str, max_results: int, client: httpx.Client | None = None) -> dict:
    params = {"q": query, "format": "json", "h": max_results}
    own_client = client is None
    client = client or httpx.Client(timeout=20)
    try:
        response = client.get(API_URL, params=params)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"could not reach DBLP ({exc}); check the network and retry") from exc
    finally:
        if own_client:
            client.close()
    if response.status_code == 429:
        raise ConnectorError("DBLP rate limit reached: wait a minute and retry")
    if "text/html" in response.headers.get("content-type", ""):
        # Observed 2026-12-06: dblp.org and its mirrors answer API clients with an
        # HTTP 202 "Making sure you're not a bot!" proof-of-work page. We do not try
        # to get around a bot check; we say clearly what happened instead.
        raise ConnectorError(
            "DBLP answered with a browser anti-bot challenge instead of JSON "
            f"(HTTP {response.status_code}); live DBLP search is unavailable right now. "
            "Use DATA_MODE=fixtures for DBLP or retry later; arXiv results are unaffected."
        )
    if response.status_code != 200:
        raise ConnectorError(f"DBLP returned HTTP {response.status_code}; retry later")
    request_url = str(httpx.URL(API_URL, params=params))
    return envelope(request_url, "live", _hits_to_items(response.json()))
