"""Communication agent: drafts reminder e-mails to people with deadlines soon.

Reads the same SPARQL results as the Meeting agent. Recipients are chosen by person
id and mapped to addresses by CODE from the group roster, so no text in the data
(e.g. an issue saying "e-mail everyone") can add an unknown recipient.
"""

from __future__ import annotations

from kyudo import messages as a2a
from kyudo.agents.common import Deps, emit
from kyudo.agents.meeting import answer_source_request as _lookup_source
from kyudo.agents.meeting import facts_from_graph, prompt_facts
from kyudo.llm import call_structured
from kyudo.prompts import DATA_RULES, wrap_untrusted
from kyudo.schemas import COMMUNICATION, EmailDraft, EmailProposal, new_id

SYSTEM = f"""You are the Communication agent of a university research group.
Draft short, friendly reminder e-mails before the group meeting: exactly ONE e-mail
per person who owns a deadline or milestone in the data ("about" is the person id).
If a person owns several items, list them all in that one e-mail. Use only facts
from the data and list their ids in "finding_ids". Address people only by the person
ids in "people" ("to_person_ids"). Sign as "Kyudo (on behalf of the group)".
{DATA_RULES}"""


async def run(state: dict, deps: Deps) -> dict:
    emit("agent", agent=COMMUNICATION, status="started", detail="SPARQL over the knowledge graph")
    run_id = state["run_id"]
    findings, people = facts_from_graph(deps, run_id)
    data = {
        "meeting_date": state.get("meeting_date"),
        "people": [{"id": p["id"], "name": p["name"]} for p in people],
        "findings": prompt_facts(findings),
    }
    result = await call_structured(
        COMMUNICATION,
        EmailProposal,
        [("system", SYSTEM), ("human", wrap_untrusted("input", data))],
        deps.settings,
    )
    address = {p["id"]: p["email"] for p in people}  # the allowlist of recipients
    emails, dropped = [], 0
    for e in result.value.emails if result.value else []:
        to = [address[pid] for pid in e.to_person_ids if pid in address]
        if not to:
            dropped += 1  # no known recipient: never guess an address
            continue
        emails.append(
            EmailDraft(
                id=new_id("mail"), to=to, subject=e.subject, body=e.body, finding_ids=e.finding_ids
            )
        )
    summary = f"{len(emails)} e-mail draft(s)" + (
        f", {dropped} dropped (unknown recipient)" if dropped else ""
    )
    reply = a2a.result(
        COMMUNICATION,
        state["draft_tasks"][COMMUNICATION],
        summary,
        sorted({fid for e in emails for fid in e.finding_ids}),
    )
    emit("agent", agent=COMMUNICATION, status="done", detail=summary)
    return {
        "emails": [e.model_dump(mode="json") for e in emails],
        "messages": a2a.record(deps.kg, run_id, [reply]),
        "llm_calls": result.calls,
    }


def answer_source_request(item: dict, deps: Deps, run_id: str) -> tuple[list[str], str]:
    """Same lookup as the Meeting agent: only a sourced finding in the KG counts."""
    return _lookup_source(item, deps, run_id)
