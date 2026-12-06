"""FastAPI app: start runs, stream their events (SSE), approve drafts, explain facts.

    POST /runs                    {"goal": "..."}           -> {"run_id"}
    GET  /runs/{id}                                         -> status, plan, draft, metrics
    GET  /runs/{id}/events?start=N  (Server-Sent Events)    -> live events of the run
    POST /runs/{id}/decision      [Decision, ...]           -> resumes the paused run
    GET  /provenance/{finding_id}                           -> the "Why?" panel data
    GET  /                                                  -> the demo UI

Run it:  uv run uvicorn kyudo.api:app
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from langgraph.types import Command
from pydantic import BaseModel, Field
from sse_starlette import EventSourceResponse

from kyudo.config import Settings, load_settings
from kyudo.runner import drive, llm_metrics
from kyudo.runtime import Runtime, new_run_config, open_runtime, run_config, run_status
from kyudo.schemas import Decision

STATIC = Path(__file__).with_name("static")
FINAL = {"awaiting_approval", "done", "error"}


class RunRequest(BaseModel):
    goal: str = Field(min_length=3, max_length=500)


@dataclass
class RunRecord:
    """In-memory event log of a run in THIS process (the durable state is in SQLite)."""

    run_id: str
    events: list[dict] = field(default_factory=list)
    status: str = "running"
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)

    async def publish(self, event: dict) -> None:
        async with self.changed:
            self.events.append(event)
            if event["type"] in FINAL:
                self.status = event["type"]
            self.changed.notify_all()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    runs: dict[str, RunRecord] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # One KG, one MCP server subprocess and one checkpointer for the whole process.
        async with open_runtime(settings) as rt:
            app.state.rt = rt
            yield

    app = FastAPI(title="Kyudo core demo", lifespan=lifespan)

    def rt() -> Runtime:
        return app.state.rt

    async def pump(record: RunRecord, graph_input) -> None:
        async for event in drive(rt().graph, graph_input, record.run_id, settings):
            await record.publish(event)

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.post("/runs")
    async def start_run(req: RunRequest) -> dict:
        run_id, _, state = new_run_config(req.goal, settings)
        record = RunRecord(run_id)
        runs[run_id] = record
        asyncio.create_task(pump(record, state))  # runs in the background
        return {"run_id": run_id}

    async def snapshot(run_id: str):
        snap = await rt().graph.aget_state(run_config(run_id))
        if not snap.values:
            raise HTTPException(404, f"unknown run {run_id!r}")
        return snap

    @app.get("/runs/{run_id}")
    async def get_run(run_id: str) -> dict:
        record = runs.get(run_id)
        snap = await rt().graph.aget_state(run_config(run_id))
        if not snap.values:
            if record is None:
                raise HTTPException(404, f"unknown run {run_id!r}")
            # started a moment ago: the first checkpoint is not written yet
            return {"run_id": run_id, "status": record.status, "draft": None}
        status = (
            record.status if record and record.status in ("running", "error") else run_status(snap)
        )
        v = snap.values
        return {
            "run_id": run_id,
            "status": status,
            "goal": v.get("goal"),
            "meeting_date": v.get("meeting_date"),
            "plan": v.get("plan"),
            "findings": v.get("findings", []),
            "messages": v.get("messages", []),
            "removed_items": v.get("removed_items", []),
            "draft": snap.interrupts[0].value if snap.interrupts else None,
            "executed": v.get("executed"),
            "metrics": llm_metrics(v.get("llm_calls") or []),
            "errors": [e for e in record.events if e["type"] == "error"] if record else [],
        }

    @app.get("/runs/{run_id}/events")
    async def events(run_id: str, start: int = 0) -> EventSourceResponse:
        record = runs.get(run_id)
        if record is None:
            # e.g. after a restart: no live events, but the checkpoint knows the status
            snap = await snapshot(run_id)
            status = run_status(snap)
            event = {"type": status}
            if snap.interrupts:
                event["draft"] = snap.interrupts[0].value
            if status == "done":
                event["executed"] = snap.values.get("executed")
            record = RunRecord(run_id, events=[event], status=status)

        async def stream():
            i = start
            while True:
                async with record.changed:
                    await record.changed.wait_for(
                        lambda seen=i: len(record.events) > seen or record.status in FINAL
                    )
                while i < len(record.events):
                    yield {"data": json.dumps(record.events[i], default=str), "id": str(i)}
                    i += 1
                if record.status in FINAL:
                    return  # the stream ends when the run pauses or finishes

        return EventSourceResponse(stream(), ping=15)

    @app.post("/runs/{run_id}/decision")
    async def decide(run_id: str, decisions: list[Decision]) -> dict:
        snap = await snapshot(run_id)
        record = runs.get(run_id)
        if not snap.interrupts or (record and record.status == "running"):
            raise HTTPException(409, "this run is not waiting for approval")
        if record is None:  # resumed after a server restart: start a fresh event log
            record = runs[run_id] = RunRecord(run_id)
        record.status = "running"
        await pump(record, Command(resume=[d.model_dump() for d in decisions]))
        after = await rt().graph.aget_state(run_config(run_id))
        return {"run_id": run_id, "status": record.status, "executed": after.values.get("executed")}

    @app.get("/provenance/{finding_id}")
    async def provenance(finding_id: str) -> dict:
        p = rt().kg.provenance(finding_id)
        if p is None:
            raise HTTPException(404, f"unknown finding {finding_id!r}")
        return p

    return app


# `uv run uvicorn kyudo.api:app` uses this instance (settings from .env / environment).
app = create_app()
