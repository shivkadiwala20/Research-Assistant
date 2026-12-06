"""A2A envelope helpers: build typed AgentMessages and record them.

Every message is (1) returned to the graph state (the `messages` list, which the UI
shows as the message log) and (2) written to the knowledge graph as a prov:Activity,
so the agents' conversation is part of the audit trail.
"""

from __future__ import annotations

from kyudo.kg.store import KnowledgeGraph
from kyudo.schemas import COORDINATOR, AgentMessage


def task(recipient: str, task_id: str, instruction: str, params: dict) -> AgentMessage:
    return AgentMessage(
        sender=COORDINATOR,
        recipient=recipient,
        performative="task",
        task_id=task_id,
        content={"instruction": instruction, "params": params},
    )


def result(
    sender: str, task_id: str, summary: str, finding_ids: list[str], errors: list[str] | None = None
) -> AgentMessage:
    return AgentMessage(
        sender=sender,
        recipient=COORDINATOR,
        performative="result",
        task_id=task_id,
        content={"summary": summary, "finding_ids": finding_ids, "errors": errors or []},
    )


def source_request(recipient: str, task_id: str, item: dict, reason: str) -> AgentMessage:
    return AgentMessage(
        sender="evidence_checker",
        recipient=recipient,
        performative="source_request",
        task_id=task_id,
        content={
            "item_id": item["id"],
            "text": _text(item),
            "reason": reason,
            "finding_ids": item.get("finding_ids", []),
        },
    )


def source_response(
    sender: str, task_id: str, item_id: str, finding_ids: list[str], note: str
) -> AgentMessage:
    return AgentMessage(
        sender=sender,
        recipient="evidence_checker",
        performative="source_response",
        task_id=task_id,
        content={
            "item_id": item_id,
            "found": bool(finding_ids),
            "finding_ids": finding_ids,
            "note": note,
        },
    )


def rejected(recipient: str, task_id: str, item: dict, reason: str) -> AgentMessage:
    return AgentMessage(
        sender="evidence_checker",
        recipient=recipient,
        performative="rejected",
        task_id=task_id,
        content={"item_id": item["id"], "text": _text(item), "reason": reason},
    )


def _text(item: dict) -> str:
    return item.get("text") or item.get("subject") or ""


def record(kg: KnowledgeGraph, run_id: str, messages: list[AgentMessage]) -> list[dict]:
    """Store messages in the KG and return them as dicts for the graph state."""
    for m in messages:
        kg.add_message(m, run_id)
    return [m.model_dump(mode="json") for m in messages]
