"""Phase 3: connectors in fixture mode, and live-mode code paths with a mocked network."""

import json

import httpx
import pytest

from kyudo.mcp_server.connectors import ConnectorError, arxiv, calendar, dblp, files, gitlab


def assert_sourced(result: dict) -> None:
    assert result["source_url"]
    assert result["retrieved_at"].endswith("+00:00")
    assert all(item["source_url"].startswith("https://") for item in result["items"])


def test_every_fixture_connector_returns_source_url_and_retrieved_at(settings):
    fx = settings.fixtures_dir
    results = [
        arxiv.search_fixture(fx, "provenance", 5),
        dblp.search_fixture(fx, "provenance", 5),
        gitlab.list_issues_fixture(fx, "demo-lab/kyudo-demo", "opened", "meeting"),
        calendar.events_fixture(fx, "2026-12-07", "2026-12-14"),
        files.thesis_milestones(fx),
        files.course_deadlines(fx),
    ]
    for result in results:
        assert result["items"], result
        assert_sourced(result)


def test_gitlab_fixture_filters_state_and_labels(settings):
    result = gitlab.list_issues_fixture(
        settings.fixtures_dir, "demo-lab/kyudo-demo", "opened", "meeting"
    )
    assert [i["iid"] for i in result["items"]] == [14, 17, 19]


def test_calendar_fixture_filters_by_date_range(settings):
    result = calendar.events_fixture(settings.fixtures_dir, "2026-12-10", "2026-12-10")
    assert [e["summary"] for e in result["items"]] == ["Demo Lab group meeting"]


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_arxiv_rate_limiter_waits_at_least_3_seconds_between_live_calls():
    clock = FakeClock()
    limiter = arxiv.RateLimiter(min_interval=3.0, clock=clock.time, sleep=clock.sleep)
    limiter.wait()  # first call: no wait
    clock.now += 1.0  # the next request comes only 1 s later
    limiter.wait()
    assert clock.slept == [pytest.approx(2.0)]
    limiter.wait()  # immediately again
    assert clock.slept[-1] == pytest.approx(3.0)


ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>http://arxiv.org/abs/9999.00001v1</id><title>A  title</title>
<summary>Text</summary><published>2026-12-01T00:00:00Z</published>
<author><name>X</name></author></entry></feed>"""


def test_arxiv_live_parses_atom_and_serves_repeat_queries_from_the_24h_cache(tmp_path):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=ATOM)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    clock = FakeClock()
    limiter = arxiv.RateLimiter(3.0, clock=clock.time, sleep=clock.sleep)
    first = arxiv.search_live("agents", 3, client=client, limiter=limiter, cache_dir=tmp_path)
    second = arxiv.search_live("agents", 3, client=client, limiter=limiter, cache_dir=tmp_path)
    assert len(calls) == 1
    assert calls[0].url.host == "export.arxiv.org"
    assert first["items"][0]["title"] == "A title"
    assert first["items"][0]["source_url"] == "https://arxiv.org/abs/9999.00001v1"
    assert second["items"] == first["items"]


def test_dblp_live_handles_single_author_objects():
    body = json.dumps(
        {
            "result": {
                "hits": {
                    "hit": [
                        {
                            "info": {
                                "title": "T.",
                                "authors": {"author": {"text": "Solo"}},
                                "year": "2025",
                                "venue": "V",
                                "url": "https://dblp.org/rec/x",
                            }
                        }
                    ]
                }
            }
        }
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))
    result = dblp.search_live("x", 1, client=client)
    assert result["items"][0]["authors"] == ["Solo"]


def test_dblp_live_explains_an_anti_bot_challenge_page():
    page = httpx.Response(
        202,
        text="<html>Making sure you're not a bot!</html>",
        headers={"content-type": "text/html; charset=utf-8"},
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: page))
    with pytest.raises(ConnectorError, match="anti-bot challenge"):
        dblp.search_live("x", 1, client=client)


def test_gitlab_live_sends_the_token_and_explains_a_401():
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        return httpx.Response(401, json={"message": "401 Unauthorized"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(ConnectorError, match="GITLAB_TOKEN"):
        gitlab.list_issues_live(
            "https://gitlab.example", "secret", "g/p", "opened", "meeting", client=client
        )
    assert seen[0].headers["PRIVATE-TOKEN"] == "secret"
    # the project path must be URL-encoded as ONE path segment (GitLab API rule)
    assert "/api/v4/projects/g%2Fp/issues" in seen[0].url.raw_path.decode()
