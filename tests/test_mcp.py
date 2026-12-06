"""Phase 3: the MCP server, called through the real MCP protocol (C7).

Most tests use the in-memory transport (same protocol, no subprocess, fast); one test
starts the real stdio subprocess the app uses.
"""

import asyncio
import dataclasses
import os

import pytest

from kyudo.mcp_client import open_toolbox

TOOLS = {
    "arxiv_search",
    "dblp_search",
    "gitlab_list_issues",
    "calendar_events",
    "thesis_milestones",
    "course_deadlines",
}

CALLS = {
    "arxiv_search": {"query": "knowledge graph", "max_results": 3},
    "dblp_search": {"query": "provenance", "max_results": 3},
    "gitlab_list_issues": {
        "project": "demo-lab/kyudo-demo",
        "state": "opened",
        "labels": "meeting",
    },
    "calendar_events": {"start": "2026-12-07", "end": "2026-12-14"},
    "thesis_milestones": {},
    "course_deadlines": {},
}


def run(coro):
    return asyncio.run(coro)


def test_server_lists_six_read_only_tools(settings):
    async def go():
        async with open_toolbox(settings) as tb:
            return tb.tool_info()

    info = run(go())
    assert set(info) == TOOLS
    for name, meta in info.items():
        assert meta["readOnlyHint"] is True, name
        assert meta["destructiveHint"] is False, name
        assert meta["description"], name


def test_every_tool_can_be_called_and_returns_sourced_json(settings):
    async def go():
        async with open_toolbox(settings) as tb:
            return {name: await tb.call(name, **args) for name, args in CALLS.items()}

    for name, result in run(go()).items():
        assert result["source_url"], name
        assert result["retrieved_at"], name
        assert result["mode"] == "fixtures", name


def test_invalid_input_gives_an_actionable_error(settings):
    async def go():
        async with open_toolbox(settings) as tb:
            try:
                await tb.call("arxiv_search", query="xy", max_results=500)
            except RuntimeError as exc:  # caught inside the session (anyio task group)
                return str(exc)
        return "no error"

    message = run(go())
    assert "max_results" in message
    assert "less than or equal to 20" in message


def test_stdio_transport_starts_the_server_as_a_subprocess(settings):
    stdio = dataclasses.replace(settings, mcp_transport="stdio")

    async def go():
        async with open_toolbox(stdio) as tb:
            return await tb.call("thesis_milestones")

    result = run(go())
    assert len(result["items"]) >= 3


# --- fixture-based evaluation set (mcp-builder method, section 8) -------------------
# Realistic read-only questions with one verifiable answer each. No LLM: we check the
# tools return the facts a model would need to answer correctly.
EVALUATION = [
    (
        "Which GitLab issues are open with label 'meeting'?",
        "gitlab_list_issues",
        CALLS["gitlab_list_issues"],
        lambda r: sorted(i["iid"] for i in r["items"]),
        [14, 17, 19],
    ),
    (
        "Which thesis milestone is due on 2026-12-11?",
        "thesis_milestones",
        {},
        lambda r: [m["title"] for m in r["items"] if m["due"] == "2026-12-11"],
        ["Thesis abstract due"],
    ),
    (
        "What is due in the course on Wednesday 2026-12-09?",
        "course_deadlines",
        {},
        lambda r: [d["title"] for d in r["items"] if d["due"] == "2026-12-09"],
        ["Exercise sheet 5 due"],
    ),
    (
        "When (UTC) does Thursday's group meeting start?",
        "calendar_events",
        {"start": "2026-12-10", "end": "2026-12-10"},
        lambda r: [e["start"] for e in r["items"] if "group meeting" in e["summary"]],
        ["2026-12-10T09:00:00+00:00"],
    ),
    (
        "How many fixture arXiv entries match 'knowledge graph'?",
        "arxiv_search",
        {"query": "knowledge graph", "max_results": 10},
        lambda r: len(r["items"]),
        1,
    ),
]


@pytest.mark.parametrize(
    "question,tool,args,extract,answer", EVALUATION, ids=[q for q, *_ in EVALUATION]
)
def test_evaluation_set(settings, question, tool, args, extract, answer):
    async def go():
        async with open_toolbox(settings) as tb:
            return await tb.call(tool, **args)

    assert extract(run(go())) == answer


@pytest.mark.live
@pytest.mark.skipif(os.environ.get("KYUDO_LIVE_TESTS") != "1", reason="needs network")
def test_live_arxiv_and_dblp_return_real_results(settings):
    live = dataclasses.replace(settings, data_mode="live")

    async def go():
        async with open_toolbox(live) as tb:
            a = await tb.call("arxiv_search", query="multi-agent provenance", max_results=2)
            try:
                d = await tb.call("dblp_search", query="provenance agents", max_results=2)
            except RuntimeError as exc:  # DBLP may serve an anti-bot page (see dblp.py)
                d = {"error": str(exc)}
            return a, d

    a, d = run(go())
    assert a["mode"] == "live" and a["items"]
    if "error" in d:
        assert "anti-bot challenge" in d["error"]
    else:
        assert d["mode"] == "live" and d["items"]
