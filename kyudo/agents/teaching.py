"""Teaching agent: course deadlines in the next N days (default 7). Deterministic."""

from __future__ import annotations

from datetime import date

from kyudo.agents.common import Deps, call_tool, emit, finish_collector, window
from kyudo.schemas import TEACHING, Finding, new_id, utcnow


async def run(payload: dict, deps: Deps) -> dict:
    emit("agent", agent=TEACHING, status="started")
    days = int(payload["subtask"].get("params", {}).get("days", 7))
    start, end = window(payload["today"], days)
    errors: list[str] = []
    res = await call_tool(TEACHING, deps, "course_deadlines", errors)
    findings = [
        Finding(
            id=new_id("f"),
            kind="deadline",
            label=f"{d['title']} ({d['course_name']})",
            about=d.get("responsible"),
            due=date.fromisoformat(d["due"]),
            source_url=d["source_url"],
            agent=TEACHING,
            retrieved_at=utcnow(),
            confidence=1.0,  # copied verbatim from the course file
            source_text=f"{d['title']}: {d['due']}",
            task_id=payload["subtask"]["id"],
        )
        for d in res["items"]
        if start <= date.fromisoformat(d["due"]) <= end
    ]
    return finish_collector(TEACHING, payload, deps, findings, errors)
