"""Phase 8a: the Research agent as a remote agent over Google's A2A protocol (a2a-sdk).

A real uvicorn server on a free local port: the Coordinator side reaches the Research
agent over HTTP (Agent Card discovery + JSON-RPC message/send), like a remote agent.
"""

import asyncio
import dataclasses
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from kyudo.a2a_research import call_remote_research, create_research_a2a_app
from kyudo.kg import queries
from kyudo.runtime import new_run_config, open_runtime

SUBTASK = {
    "id": "task-remote1",
    "agent": "research",
    "instruction": "Find recent papers on the group's project topics.",
    "params": {"topics": ["multi-agent provenance", "knowledge graph teaching"], "max_results": 3},
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def remote_url(settings):
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    config = uvicorn.Config(
        create_research_a2a_app(settings, public_url=url),
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "A2A server did not start"
        time.sleep(0.05)
    yield url
    server.should_exit = True
    thread.join(timeout=10)


def test_agent_card_describes_the_research_skill(remote_url):
    card = httpx.get(f"{remote_url}/.well-known/agent-card.json").json()
    assert card["name"] == "Kyudo Research agent"
    assert [s["id"] for s in card["skills"]] == ["find_papers"]
    iface = card["supportedInterfaces"][0]
    assert iface["protocolBinding"] == "JSONRPC" and iface["url"].startswith(remote_url)


def test_remote_research_returns_sourced_findings(remote_url):
    findings, errors, calls = asyncio.run(call_remote_research(remote_url, SUBTASK))
    assert findings, errors
    assert all(f.source_url and f.agent == "research" and f.kind == "paper" for f in findings)
    assert all(f.task_id == SUBTASK["id"] for f in findings)
    assert calls and calls[0]["role"] == "research"  # the remote agent's LLM call is reported


def test_remote_agent_unreachable_is_an_error_not_a_crash(settings):
    findings, errors, _ = asyncio.run(call_remote_research("http://127.0.0.1:9", SUBTASK))
    assert findings == [] and "A2A" in errors[0]


def test_coordinator_delegates_research_to_the_remote_agent(settings, remote_url):
    local = dataclasses.replace(settings, research_a2a_url=remote_url)

    async def go():
        async with open_runtime(local) as rt:
            run_id, config, state = new_run_config("Prepare Thursday's group meeting", local)
            await rt.graph.ainvoke(state, config)
            values = (await rt.graph.aget_state(config)).values
            papers = [
                f
                for f in rt.kg.sparql(queries.RUN_FINDINGS, run=rt.kg.run_graph(run_id))
                if f["kind"] == "paper"
            ]
            return values, papers

    values, papers = asyncio.run(go())
    assert papers, "remote findings must be stored in the local knowledge graph"
    assert all(p["source_url"] and p["agent"] == "research" for p in papers)
    reply = next(
        m for m in values["messages"] if m["sender"] == "research" and m["performative"] == "result"
    )
    assert remote_url in reply["content"]["summary"]  # the A2A hop is visible
    assert values["agenda"]  # the rest of the pipeline runs unchanged
