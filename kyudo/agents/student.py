"""Student agent: thesis milestones due in the next N days (default 10). Deterministic."""

from __future__ import annotations

from datetime import date

from kyudo.agents.common import Deps, call_tool, emit, finish_collector, window
from kyudo.schemas import STUDENT, Finding, new_id, utcnow


async def run(payload: dict, deps: Deps) -> dict:
    emit("agent", agent=STUDENT, status="started")
    days = int(payload["subtask"].get("params", {}).get("days", 10))
    start, end = window(payload["today"], days)
    errors: list[str] = []
    res = await call_tool(STUDENT, deps, "thesis_milestones", errors)
    findings = [
        Finding(
            id=new_id("f"),
            kind="milestone",
            label=f"{m['title']} ({m['thesis_title']})",
            about=m["student"],
            due=date.fromisoformat(m["due"]),
            source_url=m["source_url"],
            agent=STUDENT,
            retrieved_at=utcnow(),
            confidence=1.0,  # copied verbatim from the theses file
            source_text=f"{m['title']}: {m['due']}",
            task_id=payload["subtask"]["id"],
        )
        for m in res["items"]
        if start <= date.fromisoformat(m["due"]) <= end
    ]
    return finish_collector(STUDENT, payload, deps, findings, errors)
