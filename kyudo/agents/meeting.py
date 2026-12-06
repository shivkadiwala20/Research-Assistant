"""Meeting agent: drafts the agenda and action items.

It reads facts ONLY via SPARQL from the knowledge graph (the run graph + open action
items in the group graph). It never receives the collectors' outputs from the graph
state; that is what makes the KG the shared memory (C4).
"""

from __future__ import annotations

from kyudo import messages as a2a
from kyudo.agents.common import Deps, emit
from kyudo.kg import queries
from kyudo.llm import call_structured
from kyudo.prompts import DATA_RULES, wrap_untrusted
from kyudo.schemas import MEETING, ActionItem, AgendaItem, AgendaProposal, new_id

SYSTEM = f"""You are the Meeting agent of a university research group.
Draft the agenda and the action items for the group meeting, using ONLY the facts in
the data. Every agenda item and every action item must list in "finding_ids" the ids
of the facts it is based on (copy them exactly from the data). Do not add items that
no fact supports. "owner" must be a person id from "people" or null. Keep items short.
Write the facts themselves into each item, never a category name. Example of a good
agenda item: "Open issues: #14 SPARQL query misses open action items; #17 Prepare demo
for the project review". Build the agenda in this order, skipping a part with no facts:
first the open action items from the last meeting, then all open GitLab issues in one
item, then all deadlines and thesis milestones in one item (with their dates), then the
3 new papers with the highest confidence in one item.
Action items: one per deadline or milestone, owner = that fact's "about".
{DATA_RULES}"""


def facts_from_graph(deps: Deps, run_id: str) -> tuple[list[dict], list[dict]]:
    """Run facts + open action items + people, all read with named SPARQL queries."""
    kg = deps.kg
    findings = kg.sparql(queries.RUN_FINDINGS, run=kg.run_graph(run_id))
    findings += kg.sparql(queries.OPEN_ACTION_ITEMS)
    people = kg.sparql(queries.PEOPLE)
    for f in findings:
        f["confidence"] = float(f["confidence"])
        f["source_text"] = (f.get("source_text") or "")[:300]
    return findings, people


def prompt_facts(findings: list[dict]) -> list[dict]:
    keep = ("id", "kind", "label", "about", "due", "confidence", "source_text")
    return [{k: f.get(k) for k in keep} for f in findings]


async def run(state: dict, deps: Deps) -> dict:
    emit("agent", agent=MEETING, status="started", detail="SPARQL over the knowledge graph")
    run_id = state["run_id"]
    findings, people = facts_from_graph(deps, run_id)
    data = {
        "meeting_date": state.get("meeting_date"),
        "people": [{"id": p["id"], "name": p["name"]} for p in people],
        "findings": prompt_facts(findings),
    }
    result = await call_structured(
        MEETING,
        AgendaProposal,
        [("system", SYSTEM), ("human", wrap_untrusted("input", data))],
        deps.settings,
    )
    person_ids = {p["id"] for p in people}
    agenda, action_items = [], []
    if result.value:
        for item in result.value.agenda:
            agenda.append(
                AgendaItem(
                    id=new_id("ag"),
                    text=item.text,
                    finding_ids=item.finding_ids,
                    owner=item.owner if item.owner in person_ids else None,
                )
            )
        for item in result.value.action_items:
            action_items.append(
                ActionItem(
                    id=new_id("act"),
                    text=item.text,
                    finding_ids=item.finding_ids,
                    due=item.due,
                    owner=item.owner if item.owner in person_ids else None,
                )
            )
    task_id = state["draft_tasks"][MEETING]
    reply = a2a.result(
        MEETING,
        task_id,
        f"{len(agenda)} agenda item(s), {len(action_items)} action item(s)",
        sorted({fid for i in agenda + action_items for fid in i.finding_ids}),
    )
    emit("agent", agent=MEETING, status="done", detail=reply.content["summary"])
    return {
        "agenda": [a.model_dump(mode="json") for a in agenda],
        "action_items": [a.model_dump(mode="json") for a in action_items],
        "messages": a2a.record(deps.kg, run_id, [reply]),
        "llm_calls": result.calls,
    }


def answer_source_request(item: dict, deps: Deps, run_id: str) -> tuple[list[str], str]:
    """One chance to back an item with a sourced finding: look it up in the graph.

    Deterministic on purpose: a finding qualifies only if its label occurs in the item's
    text. If nothing qualifies we say so honestly instead of guessing.
    """
    findings, _ = facts_from_graph(deps, run_id)
    text = (item.get("text") or item.get("subject") or "").lower()
    matches = [f["id"] for f in findings if f["label"].lower() in text and f.get("source_url")]
    if matches:
        return matches, "found sourced finding(s) in the knowledge graph"
    return [], "no finding in the knowledge graph supports this statement"
