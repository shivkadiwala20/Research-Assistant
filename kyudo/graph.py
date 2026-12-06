"""The LangGraph StateGraph: orchestrator-worker with parallel fan-out (C1, C2).

    START -> coordinator --Send--> research | project | teaching | student   (one superstep)
          -> meeting + communication                       (next superstep, read the KG)
          -> evidence_checker --(unsourced items, round 0)--> source_round --+
                 ^------------------------------------------------------------+
          -> approval (interrupt: waits for the human)  -> execute -> END

Nodes are small closures over `Deps` (settings, knowledge graph, MCP toolbox), so the
graph has no globals and tests can build it with fixture data.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from kyudo import execute
from kyudo.agents import (
    communication,
    coordinator,
    evidence_checker,
    meeting,
    project,
    research,
    student,
    teaching,
)
from kyudo.agents.common import Deps
from kyudo.schemas import COLLECTORS, Decision


class KyudoState(TypedDict, total=False):
    goal: str
    run_id: str
    today: str
    meeting_date: str
    plan: dict
    task_message_ids: dict[str, str]  # task_id -> id of the `task` message that started it
    draft_tasks: dict[str, str]  # drafting agent -> its task_id
    # operator.add reducers: parallel collectors APPEND to these lists in the same
    # superstep instead of overwriting each other.
    findings: Annotated[list[dict], operator.add]
    messages: Annotated[list[dict], operator.add]
    llm_calls: Annotated[list[dict], operator.add]
    errors: Annotated[list[str], operator.add]
    agenda: list[dict]
    action_items: list[dict]
    emails: list[dict]
    # Evidence Checker + human-in-the-loop
    pending_requests: list[dict]  # source requests waiting for an answer
    source_rounds: int  # 0 before the send-back round, 1 after (max one round)
    removed_items: list[dict]
    decisions: list[dict]
    executed: dict  # what the execute node wrote


def fan_out(state: KyudoState) -> list[Send]:
    """One Send per sub-task: LangGraph runs all of them in the same superstep."""
    return [
        Send(
            st["agent"],
            {
                "subtask": st,
                "run_id": state["run_id"],
                "today": state["today"],
                "task_message_id": state["task_message_ids"][st["id"]],
            },
        )
        for st in state["plan"]["subtasks"]
    ]


def after_check(state: KyudoState) -> str:
    """Unsourced items get one send-back round; otherwise go to the human."""
    return "source_round" if state.get("pending_requests") else "approval"


def approval(state: KyudoState) -> dict:
    """Pause for the human. NO side effects here: on resume LangGraph re-runs this node
    from the start, so anything before interrupt() would run twice."""
    draft = {
        "agenda": state.get("agenda") or [],
        "action_items": state.get("action_items") or [],
        "emails": state.get("emails") or [],
        "removed_items": state.get("removed_items") or [],
    }
    decisions = interrupt(draft)  # returns the value passed in Command(resume=...)
    return {"decisions": [Decision.model_validate(d).model_dump() for d in decisions]}


def build_graph(deps: Deps, checkpointer: Any = None):
    collectors = {
        "research": research,
        "project": project,
        "teaching": teaching,
        "student": student,
    }

    async def coordinator_node(state: KyudoState) -> dict:
        return await coordinator.run(state, deps)

    def collector_node(module):
        async def node(payload: dict) -> dict:  # payload = the Send argument
            return await module.run(payload, deps)

        return node

    async def meeting_node(state: KyudoState) -> dict:
        return await meeting.run(state, deps)

    async def communication_node(state: KyudoState) -> dict:
        return await communication.run(state, deps)

    async def evidence_node(state: KyudoState) -> dict:
        return await evidence_checker.run(state, deps)

    async def source_round_node(state: KyudoState) -> dict:
        return await evidence_checker.answer_requests(state, deps)

    async def execute_node(state: KyudoState) -> dict:
        return await execute.run(state, deps)

    g = StateGraph(KyudoState)
    g.add_node("coordinator", coordinator_node)
    for name in COLLECTORS:
        g.add_node(name, collector_node(collectors[name]))
    g.add_node("meeting", meeting_node)
    g.add_node("communication", communication_node)
    g.add_node("evidence_checker", evidence_node)
    g.add_node("source_round", source_round_node)
    g.add_node("approval", approval)
    g.add_node("execute", execute_node)

    g.add_edge(START, "coordinator")
    g.add_conditional_edges("coordinator", fan_out, list(COLLECTORS))
    for name in COLLECTORS:
        # Meeting and Communication run once, in the superstep after the collectors.
        g.add_edge(name, "meeting")
        g.add_edge(name, "communication")
    g.add_edge(["meeting", "communication"], "evidence_checker")  # waits for both
    g.add_conditional_edges("evidence_checker", after_check, ["source_round", "approval"])
    g.add_edge("source_round", "evidence_checker")
    g.add_edge("approval", "execute")
    g.add_edge("execute", END)
    return g.compile(checkpointer=checkpointer)
