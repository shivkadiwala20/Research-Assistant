"""Drive a run and turn LangGraph's stream into simple UI events.

Shared by the API (SSE to the browser) and the CLI demo, so both show the same thing.
We stream two LangGraph modes at once:
- "custom": events the agents emit themselves (started, tool_call, findings, done)
- "updates": what each node wrote to the state (we forward the new A2A messages)
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from kyudo.config import Settings
from kyudo.runtime import run_config, run_status


def to_events(mode: str, chunk: Any) -> list[dict]:
    if mode == "custom":
        return [chunk]
    events: list[dict] = []
    for node, update in (chunk or {}).items():
        if node.startswith("__") or not isinstance(update, dict):
            continue  # "__interrupt__" is handled once the stream ends
        events += [{"type": "message", **m} for m in update.get("messages") or []]
    return events


def llm_metrics(calls: list[dict], wall_seconds: float | None = None) -> dict:
    """How many LLM requests a run made, the tokens (if reported) and the time."""

    def total(key: str) -> int | None:
        values = [c[key] for c in calls if c.get(key) is not None]
        return sum(values) if values else None

    by_role: dict[str, int] = {}
    for c in calls:
        by_role[c["role"]] = by_role.get(c["role"], 0) + 1
    return {
        "llm_calls": len(calls),
        "llm_failed_attempts": sum(1 for c in calls if not c["ok"]),
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        "llm_seconds": round(sum(c["duration_s"] for c in calls), 2),
        "wall_seconds": round(wall_seconds, 2) if wall_seconds is not None else None,
        "calls_by_role": by_role,
    }


def _log_metrics(settings: Settings, run_id: str, phase: str, metrics: dict) -> None:
    path = settings.kg_path.parent / "run_metrics.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {
        "when": datetime.now(UTC).isoformat(timespec="seconds"),
        "run_id": run_id,
        "phase": phase,
        "model": None if settings.use_fake_llm else settings.llm_model,
        "fake_llm": settings.use_fake_llm,
        **metrics,
    }
    with path.open("a") as fh:
        fh.write(json.dumps(line) + "\n")


async def drive(
    graph: Any, graph_input: Any, run_id: str, settings: Settings
) -> AsyncIterator[dict]:
    """Run (or resume) until the graph pauses or ends, yielding UI events."""
    config = run_config(run_id)
    started = time.perf_counter()
    try:
        async for mode, chunk in graph.astream(
            graph_input, config, stream_mode=["custom", "updates"]
        ):
            for event in to_events(mode, chunk):
                yield event
    except Exception as exc:  # show the failure in the UI instead of hanging
        yield {"type": "error", "detail": f"{type(exc).__name__}: {exc}"[:500]}
        return
    snap = await graph.aget_state(config)
    status = run_status(snap)
    metrics = llm_metrics(snap.values.get("llm_calls") or [], time.perf_counter() - started)
    phase = "until_approval" if status == "awaiting_approval" else "after_approval"
    _log_metrics(settings, run_id, phase, metrics)
    if status == "awaiting_approval":
        yield {"type": "awaiting_approval", "draft": snap.interrupts[0].value, "metrics": metrics}
    elif status == "done":
        yield {"type": "done", "executed": snap.values.get("executed"), "metrics": metrics}
    else:
        yield {"type": "error", "detail": f"run ended in status {status!r}"}
