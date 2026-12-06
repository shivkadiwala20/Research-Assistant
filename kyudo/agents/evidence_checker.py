"""Evidence Checker: "No source, no statement" (C9).

1. Rule check (no LLM): every cited finding exists in the KG and has prov:wasDerivedFrom.
   An item that cites nothing fails.
2. Send-back (A2A): each failing item gets ONE `source_request` to the agent that
   drafted it; that agent answers with a `source_response` (see `answer_requests`).
3. Second pass: items that still fail are removed, with the reason, and the drafting
   agent gets a `rejected` message.
4. LLM check (live LLM only): does the sentence match the stored source text? Low
   confidence flags the item for the user instead of deleting it.
5. Findings behind kept items are marked kyudo:Verified.
"""

from __future__ import annotations

from collections.abc import Iterator

from kyudo import messages as a2a
from kyudo.agents import communication, meeting
from kyudo.agents.common import Deps, emit
from kyudo.llm import call_structured
from kyudo.prompts import DATA_RULES, wrap_untrusted
from kyudo.schemas import (
    COMMUNICATION,
    EVIDENCE_CHECKER,
    MEETING,
    RemovedItem,
    SourceCheck,
)

ITEM_LISTS = (("agenda", "agenda"), ("action_items", "action_item"), ("emails", "email"))

SOURCE_CHECK_SYSTEM = f"""You check facts. Decide whether the STATEMENT is supported by
the SOURCE TEXTS. Answer supported=true only if the sources say it. Give a confidence
between 0 and 1 and a one-sentence reason.
{DATA_RULES}"""

# Who answers a source request for an item they drafted.
SOURCE_HANDLERS = {
    MEETING: meeting.answer_source_request,
    COMMUNICATION: communication.answer_source_request,
}


def iter_items(state: dict) -> Iterator[tuple[str, str, dict]]:
    for key, item_type in ITEM_LISTS:
        for item in state.get(key) or []:
            yield key, item_type, item


def item_text(item: dict) -> str:
    return item.get("text") or f"{item.get('subject', '')}\n{item.get('body', '')}".strip()


def rule_check(item: dict, deps: Deps) -> str | None:
    """Return why the item fails, or None if every cited finding is sourced."""
    ids = item.get("finding_ids") or []
    if not ids:
        return "it cites no finding, so there is no source for it"
    missing = [fid for fid in ids if not deps.kg.has_source(fid)]
    if missing:
        return f"cited finding(s) {missing} are not in the knowledge graph or have no source"
    return None


async def run(state: dict, deps: Deps) -> dict:
    round_no = state.get("source_rounds", 0)
    emit(
        "agent",
        agent=EVIDENCE_CHECKER,
        status="started",
        detail=f"rule check (round {round_no + 1})",
    )
    run_id = state["run_id"]
    task_id = state["draft_tasks"][EVIDENCE_CHECKER]
    failing = [
        (key, t, item, reason)
        for key, t, item in iter_items(state)
        if (reason := rule_check(item, deps))
    ]

    # --- send-back: one round only -------------------------------------------------
    if failing and round_no == 0:
        msgs, pending = [], []
        for _, item_type, item, reason in failing:
            recipient = item.get("drafted_by") or MEETING
            msgs.append(a2a.source_request(recipient, task_id, item, reason))
            pending.append(
                {
                    "item_id": item["id"],
                    "item_type": item_type,
                    "recipient": recipient,
                    "reason": reason,
                }
            )
        emit(
            "agent",
            agent=EVIDENCE_CHECKER,
            status="tool_call",
            detail=f"{len(msgs)} source request(s) sent back",
        )
        return {"pending_requests": pending, "messages": a2a.record(deps.kg, run_id, msgs)}

    # --- final pass: remove what is still unsourced -----------------------------------
    failing_ids = {item["id"] for _, _, item, _ in failing}
    removed, rejections = [], []
    for _, item_type, item, reason in failing:
        removed.append(
            RemovedItem(
                item_id=item["id"],
                item_type=item_type,
                text=item_text(item),
                reason=f"No source, no statement: {reason}.",
            )
        )
        rejections.append(a2a.rejected(item.get("drafted_by") or MEETING, task_id, item, reason))
        for fid in item.get("finding_ids") or []:
            if deps.kg.finding(fid) and not deps.kg.has_source(fid):
                deps.kg.set_verification(fid, "NoSource")

    kept: dict[str, list[dict]] = {key: [] for key, _ in ITEM_LISTS}
    for key, _, item in iter_items(state):
        if item["id"] not in failing_ids:
            kept[key].append(dict(item))

    calls: list[dict] = []
    if not deps.settings.use_fake_llm:  # step 4 only with a real model
        for key in kept:
            for item in kept[key]:
                calls += await _llm_source_check(item, deps)

    verified = {fid for key in kept for item in kept[key] for fid in item["finding_ids"]}
    for fid in verified:
        deps.kg.set_verification(fid, "Verified")
    deps.kg.save()

    summary = f"{sum(len(v) for v in kept.values())} item(s) verified, {len(removed)} removed"
    reply = a2a.result(EVIDENCE_CHECKER, task_id, summary, sorted(verified))
    emit(
        "agent",
        agent=EVIDENCE_CHECKER,
        status="done",
        detail=summary,
        removed=[r.text for r in removed],
    )
    return {
        **kept,
        "removed_items": [r.model_dump(mode="json") for r in removed],
        "pending_requests": [],
        "messages": a2a.record(deps.kg, run_id, [*rejections, reply]),
        "llm_calls": calls,
    }


async def _llm_source_check(item: dict, deps: Deps) -> list[dict]:
    """Ask the model whether the item's sentence is supported; flag it if unsure."""
    sources = []
    for fid in item["finding_ids"]:
        f = deps.kg.finding(fid)
        if f:
            sources.append({"label": f["label"], "source_text": (f.get("source_text") or "")[:500]})
    data = {"statement": item_text(item), "sources": sources}
    result = await call_structured(
        EVIDENCE_CHECKER,
        SourceCheck,
        [("system", SOURCE_CHECK_SYSTEM), ("human", wrap_untrusted("input", data))],
        deps.settings,
    )
    check = result.value
    if check is None:
        item["flag"] = "LLM source check failed; please check this item yourself"
    elif not check.supported or check.confidence < deps.settings.evidence_threshold:
        item["flag"] = f"Source check unsure ({check.confidence:.2f}): {check.reason}"
    return result.calls


async def answer_requests(state: dict, deps: Deps) -> dict:
    """The send-back round: each drafting agent gets one chance to supply a source."""
    run_id = state["run_id"]
    task_id = state["draft_tasks"][EVIDENCE_CHECKER]
    lists = {key: [dict(i) for i in state.get(key) or []] for key, _ in ITEM_LISTS}
    by_id = {item["id"]: item for items in lists.values() for item in items}
    msgs = []
    for req in state.get("pending_requests") or []:
        agent, item = req["recipient"], by_id[req["item_id"]]
        emit(
            "agent",
            agent=agent,
            status="tool_call",
            detail=f"answering source request for: {item_text(item)[:60]}",
        )
        handler = SOURCE_HANDLERS.get(agent)
        if handler is None:
            fids, note = [], f"{agent} cannot answer source requests"
        else:
            fids, note = handler(item, deps, run_id)
        if fids:
            item["finding_ids"] = sorted(set(item.get("finding_ids", [])) | set(fids))
        msgs.append(a2a.source_response(agent, task_id, item["id"], fids, note))
        emit(
            "agent",
            agent=agent,
            status="done",
            detail=f"source request answered: {'found' if fids else 'no source'}",
        )
    return {
        **lists,
        "source_rounds": 1,
        "pending_requests": [],
        "messages": a2a.record(deps.kg, run_id, msgs),
    }
