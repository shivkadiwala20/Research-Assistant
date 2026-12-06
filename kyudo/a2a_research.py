"""Phase 8a: the Research agent as a remote agent over Google's A2A protocol (a2a-sdk 1.4).

Server: an Agent Card at /.well-known/agent-card.json and a JSON-RPC endpoint. A request
is an A2A Message with one data part {"subtask": {...}} (the Coordinator's sub-task); the
reply is a completed A2A Task with one artifact {"findings", "errors", "llm_calls"}.
The remote agent is stateless: it searches (its own MCP tools) and ranks (its own LLM),
but it does NOT write the caller's knowledge graph. The caller stores the findings and
their provenance, so "no source, no statement" still holds on the Coordinator side.

    uv run python -m kyudo.a2a_research          # serves on 127.0.0.1:9001
    RESEARCH_A2A_URL=http://127.0.0.1:9001 uv run python scripts/demo.py --offline

API checked against the installed a2a-sdk 1.4.0 source (protobuf types, A2A spec 1.0).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import httpx
from a2a.client import A2AClientError, ClientConfig, create_client
from a2a.helpers import get_data_parts, new_data_part, new_message, new_task_from_user_message
from a2a.helpers import new_text_message as text_message
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    Role,
    SendMessageRequest,
    TaskState,
)
from starlette.applications import Starlette

from kyudo.agents.common import Deps
from kyudo.agents.research import find_papers
from kyudo.config import Settings, load_settings
from kyudo.mcp_client import open_toolbox
from kyudo.schemas import Finding

RPC_PATH = "/a2a"
DEFAULT_URL = "http://127.0.0.1:9001"


def research_agent_card(public_url: str) -> AgentCard:
    return AgentCard(
        name="Kyudo Research agent",
        description="Finds recent papers (arXiv, DBLP) on given topics and rates their "
        "relevance. Every finding carries its source URL and retrieval time.",
        version="0.1.0",
        supported_interfaces=[
            AgentInterface(
                url=public_url.rstrip("/") + RPC_PATH,
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            )
        ],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        skills=[
            AgentSkill(
                id="find_papers",
                name="Find related papers",
                description='Input: data part {"subtask": {"id", "params": {"topics": '
                '[...], "max_results": n}}}. Output: artifact with sourced findings.',
                tags=["research", "papers", "provenance"],
                examples=[
                    '{"subtask": {"id": "task-1", "params": {"topics": '
                    '["multi-agent provenance"], "max_results": 3}}}'
                ],
            )
        ],
    )


class ResearchExecutor(AgentExecutor):
    def __init__(self, deps_holder: dict):
        self._deps = deps_holder  # filled by the app lifespan (needs the MCP toolbox)

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        if context.current_task is None:
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)
        data = next(iter(get_data_parts(context.message.parts)), None)
        subtask = data.get("subtask") if isinstance(data, dict) else None
        if not isinstance(subtask, dict) or not subtask.get("id"):
            await updater.reject(
                text_message(
                    'expected one data part {"subtask": {"id": ...}}',
                    context_id=task.context_id,
                    task_id=task.id,
                )
            )
            return
        await updater.start_work()
        findings, errors, calls = await find_papers(subtask, self._deps["deps"])
        payload = {
            "findings": [f.model_dump(mode="json") for f in findings],
            "errors": errors,
            "llm_calls": calls,
        }
        await updater.add_artifact([new_data_part(payload)], name="findings")
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task
        if task:
            await TaskUpdater(event_queue, task.id, task.context_id).cancel()


def create_research_a2a_app(settings: Settings, public_url: str | None = None) -> Starlette:
    public_url = public_url or os.environ.get("RESEARCH_A2A_PUBLIC_URL", DEFAULT_URL)
    card = research_agent_card(public_url)
    holder: dict = {}
    handler = DefaultRequestHandler(
        agent_executor=ResearchExecutor(holder), task_store=InMemoryTaskStore(), agent_card=card
    )

    @asynccontextmanager
    async def lifespan(app):
        async with open_toolbox(settings) as toolbox:
            holder["deps"] = Deps(settings=settings, kg=None, toolbox=toolbox)  # no KG here
            yield

    routes = create_agent_card_routes(card) + create_jsonrpc_routes(handler, rpc_url=RPC_PATH)
    return Starlette(routes=routes, lifespan=lifespan)


async def call_remote_research(
    url: str, subtask: dict, timeout: float = 600.0
) -> tuple[list[Finding], list[str], list[dict]]:
    """Coordinator side: discover the agent card, send the sub-task, read the artifact.

    Network or protocol problems become an error string (the run continues without
    papers) instead of crashing the graph.
    """
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            client = await create_client(url, ClientConfig(streaming=False, httpx_client=http))
            request = SendMessageRequest(
                message=new_message([new_data_part({"subtask": subtask})], role=Role.ROLE_USER)
            )
            task = None
            async for response in client.send_message(request):
                if response.HasField("task"):
                    task = response.task
            await client.close()
    except (A2AClientError, httpx.HTTPError, OSError) as exc:
        return [], [f"A2A research agent at {url} unreachable: {type(exc).__name__}: {exc}"], []

    if task is None or task.status.state != TaskState.TASK_STATE_COMPLETED:
        state = TaskState.Name(task.status.state) if task else "no task"
        return [], [f"A2A research agent at {url} did not complete the task ({state})"], []
    payload = next((d for a in task.artifacts for d in get_data_parts(a.parts)), {})
    findings, errors = [], list(payload.get("errors", []))
    for raw in payload.get("findings", []):
        try:
            findings.append(Finding.model_validate(raw))
        except ValueError as exc:  # a remote agent is untrusted input too
            errors.append(f"invalid finding from A2A agent: {str(exc).splitlines()[0]}")
    calls = [_ints(c) for c in payload.get("llm_calls", [])]
    return findings, errors, calls


def _ints(call: dict) -> dict:
    """protobuf Struct numbers are doubles; token counts are integers again."""
    for key in ("attempt", "input_tokens", "output_tokens"):
        if isinstance(call.get(key), float):
            call[key] = int(call[key])
    return call


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_research_a2a_app(load_settings()), host="127.0.0.1", port=9001)
