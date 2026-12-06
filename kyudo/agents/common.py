"""What every agent shares: its dependencies, UI events, and the collector pattern.

Why a separate module: the four collectors do the same four steps (call MCP tools,
optional LLM step, write findings to the KG, reply to the Coordinator). Writing that
once keeps each collector file down to the part that is actually different.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from langgraph.config import get_stream_writer

from kyudo import messages as a2a
from kyudo.config import Settings
from kyudo.kg.store import InvalidFinding, KnowledgeGraph
from kyudo.mcp_client import Toolbox
from kyudo.schemas import Finding


@dataclass
class Deps:
    """Everything a node needs besides the graph state (passed in, never global)."""

    settings: Settings
    kg: KnowledgeGraph
    toolbox: Toolbox


def emit(event: str, **data: Any) -> None:
    """Send a live event to whoever streams the graph (UI timeline, CLI demo)."""
    try:
        writer = get_stream_writer()
    except Exception:  # called outside a running graph (e.g. a unit test)
        return
    writer({"type": event, **data})


async def call_tool(agent: str, deps: Deps, tool: str, errors: list[str], **args: Any) -> dict:
    """Call an MCP tool; on failure record the error and return an empty result."""
    emit("agent", agent=agent, status="tool_call", detail=f"{tool}({_short(args)})")
    try:
        return await deps.toolbox.call(tool, **args)
    except RuntimeError as exc:
        errors.append(str(exc)[:300])
        emit("agent", agent=agent, status="error", detail=str(exc)[:200])
        return {"items": []}


def _short(args: dict) -> str:
    return ", ".join(f"{k}={v!r}" for k, v in args.items())[:120]


def window(today: str, days: int) -> tuple[date, date]:
    start = date.fromisoformat(today)
    return start, start + timedelta(days=days)


def finish_collector(
    agent: str,
    payload: dict,
    deps: Deps,
    findings: list[Finding],
    errors: list[str],
    llm_calls: list[dict] | None = None,
    via: str | None = None,
) -> dict:
    """Write findings to the KG (SHACL-checked) and reply to the Coordinator."""
    run_id, subtask = payload["run_id"], payload["subtask"]
    stored: list[Finding] = []
    for f in findings:
        try:
            deps.kg.add_finding(f, run_id)
            stored.append(f)
        except InvalidFinding as exc:  # e.g. an item without a source URL
            errors.append(str(exc).splitlines()[0])
    deps.kg.save()
    emit(
        "agent",
        agent=agent,
        status="findings",
        count=len(stored),
        labels=[f.label for f in stored][:6],
    )
    summary = f"{len(stored)} finding(s)" + (f" via {via}" if via else "")
    reply = a2a.result(agent, subtask["id"], summary, [f.id for f in stored], errors)
    emit("agent", agent=agent, status="done")
    return {
        "findings": [f.model_dump(mode="json") for f in stored],
        "messages": a2a.record(deps.kg, run_id, [reply]),
        "llm_calls": llm_calls or [],
    }
