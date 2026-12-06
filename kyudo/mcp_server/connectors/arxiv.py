"""arXiv search via the public Atom API (no key needed).

arXiv asks API users to make at most one request every 3 seconds, so live calls go
through a RateLimiter, and results are cached on disk for 24 hours.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from pathlib import Path

import feedparser
import httpx

from kyudo.mcp_server.connectors import (
    ConnectorError,
    envelope,
    fixture_url,
    matches_all_words,
)

API_URL = "https://export.arxiv.org/api/query"
CACHE_TTL_S = 24 * 3600


class RateLimiter:
    """Blocks until `min_interval` seconds have passed since the previous call.

    `clock` and `sleep` are injectable so tests can use a fake clock and run instantly.
    """

    def __init__(
        self,
        min_interval: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.min_interval = min_interval
        self.clock = clock
        self.sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        now = self.clock()
        if self._last is not None:
            remaining = self.min_interval - (now - self._last)
            if remaining > 0:
                self.sleep(remaining)
                now = self.clock()
        self._last = now


_DEFAULT_LIMITER = RateLimiter()


def _entries_to_items(feed_text: str) -> list[dict]:
    feed = feedparser.parse(feed_text)
    items = []
    for e in feed.entries:
        url = e.get("id", "").replace("http://", "https://", 1)
        items.append(
            {
                "id": url.rsplit("/", 1)[-1],
                "title": " ".join(e.get("title", "").split()),
                "authors": [a.get("name", "") for a in e.get("authors", [])],
                "published": (e.get("published") or "")[:10],
                "summary": " ".join(e.get("summary", "").split())[:600],
                "source_url": url,
            }
        )
    return items


def search_fixture(fixtures_dir: Path, query: str, max_results: int) -> dict:
    path = fixtures_dir / "arxiv.xml"
    items = [
        i
        for i in _entries_to_items(path.read_text())
        if matches_all_words(query, f"{i['title']} {i['summary']}")
    ]
    return envelope(fixture_url(path), "fixtures", items[:max_results])


def search_live(
    query: str,
    max_results: int,
    client: httpx.Client | None = None,
    limiter: RateLimiter | None = None,
    cache_dir: Path | None = None,
) -> dict:
    search = " AND ".join(f"all:{w}" for w in query.split())
    params = {"search_query": search, "start": 0, "max_results": max_results, "sortBy": "relevance"}
    request_url = str(httpx.URL(API_URL, params=params))

    cache_file = None
    if cache_dir is not None:
        key = hashlib.sha256(request_url.encode()).hexdigest()[:32]
        cache_file = cache_dir / "arxiv" / f"{key}.json"
        if cache_file.exists():
            cached = json.loads(cache_file.read_text())
            if time.time() - cached["saved_at"] < CACHE_TTL_S:
                return cached["result"]

    (limiter or _DEFAULT_LIMITER).wait()
    own_client = client is None
    client = client or httpx.Client(timeout=20)
    try:
        response = client.get(API_URL, params=params)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"could not reach arXiv ({exc}); check the network and retry") from exc
    finally:
        if own_client:
            client.close()
    if response.status_code == 429 or response.status_code == 503:
        raise ConnectorError("arXiv rate limit reached: wait at least 3 s and retry")
    if response.status_code != 200:
        raise ConnectorError(f"arXiv returned HTTP {response.status_code}; retry later")

    result = envelope(request_url, "live", _entries_to_items(response.text))
    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"saved_at": time.time(), "result": result}))
    return result
