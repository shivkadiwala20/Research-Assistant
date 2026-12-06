"""Open everything a run needs, in one place: KG, MCP session, SQLite checkpointer, graph.

Used by the API (once per process), the CLI demo and the tests.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from kyudo.agents.common import Deps
from kyudo.config import Settings
from kyudo.graph import build_graph
from kyudo.kg.fuseki import open_kg
from kyudo.kg.seed import seed_group
from kyudo.kg.store import KnowledgeGraph
from kyudo.mcp_client import Toolbox, open_toolbox
from kyudo.schemas import new_id


@dataclass
class Runtime:
    settings: Settings
    kg: KnowledgeGraph
    toolbox: Toolbox
    graph: Any  # CompiledStateGraph


@asynccontextmanager
async def open_runtime(settings: Settings) -> AsyncIterator[Runtime]:
    kg = open_kg(settings)  # local TriG file, or Fuseki (KG_STORE=fuseki)
    seed_group(kg, settings.fixtures_dir)
    settings.checkpoint_db.parent.mkdir(parents=True, exist_ok=True)
    # SQLite checkpoints make a paused run (waiting for approval) survive a restart.
    async with AsyncSqliteSaver.from_conn_string(str(settings.checkpoint_db)) as saver:
        async with open_toolbox(settings) as toolbox:
            graph = build_graph(Deps(settings, kg, toolbox), checkpointer=saver)
            yield Runtime(settings, kg, toolbox, graph)


def run_config(run_id: str) -> dict:
    """thread_id = run_id: every run is its own checkpointed conversation."""
    return {"configurable": {"thread_id": run_id}}


def new_run_config(goal: str, settings: Settings) -> tuple[str, dict, dict]:
    run_id = new_id("run")
    state = {
        "goal": goal,
        "run_id": run_id,
        "today": settings.today.isoformat(),
        "source_rounds": 0,
    }
    return run_id, run_config(run_id), state


async def resume_run(graph: Any, run_id: str, decisions: list[dict]) -> None:
    """Continue a paused run: the list becomes the return value of interrupt()."""
    await graph.ainvoke(Command(resume=decisions), run_config(run_id))


def run_status(snapshot: Any) -> str:
    """Derive a run's status from its latest checkpoint (works after a restart)."""
    if snapshot is None or not snapshot.values:
        return "unknown"
    if snapshot.interrupts:
        return "awaiting_approval"
    if not snapshot.next:
        return "done" if snapshot.values.get("executed") else "stopped"
    return "running"
