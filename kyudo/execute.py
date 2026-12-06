"""The `execute` node: the ONLY code that writes anything outside the knowledge graph.

It runs after the human decided (approve / edit / reject per item). Items without a
decision are treated as not approved. E-mails are not sent: "sending" in this demo
means writing an .eml file to outbox/. Every decision is appended to the audit log.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from email.message import EmailMessage
from email.utils import formatdate
from pathlib import Path

from kyudo.agents.common import Deps, emit
from kyudo.kg.queries import OPEN_ACTION_ITEMS
from kyudo.schemas import MEETING, Finding, new_id, utcnow

SENDER = "kyudo@demo-lab.example"


def _apply(item: dict, decision: dict | None, field: str) -> dict | None:
    """Return the item to execute (edited if needed), or None if not approved."""
    if decision is None or decision["action"] == "reject":
        return None
    if decision["action"] == "edit":
        return {**item, field: decision["edited_text"]}
    return item


def _write_email(outbox: Path, run_id: str, mail: dict) -> Path:
    msg = EmailMessage()
    msg["From"] = SENDER
    msg["To"] = ", ".join(mail["to"])
    msg["Subject"] = mail["subject"]
    msg["Date"] = formatdate(localtime=False)
    msg["X-Kyudo-Run"] = run_id
    msg["X-Kyudo-Findings"] = ", ".join(mail["finding_ids"])
    msg.set_content(mail["body"])
    outbox.mkdir(parents=True, exist_ok=True)
    path = outbox / f"{run_id}-{mail['id']}.eml"
    path.write_bytes(bytes(msg))
    return path


def _sources(deps: Deps, finding_ids: list[str]) -> str:
    urls = []
    for fid in finding_ids:
        f = deps.kg.finding(fid)
        if f and f.get("source_url"):
            urls.append(f["source_url"])
    return ", ".join(dict.fromkeys(urls)) or "none"


def _write_minutes(deps: Deps, state: dict, agenda: list[dict], actions: list[dict]) -> Path:
    day = state.get("meeting_date") or date.today().isoformat()
    lines = [
        f"# Group meeting {day}",
        "",
        f"Prepared by Kyudo (run `{state['run_id']}`), approved by {deps.settings.user}.",
        "",
        "## Agenda",
        "",
    ]
    lines += [
        f"{n}. {a['text']}  \n   _Sources: {_sources(deps, a['finding_ids'])}_"
        for n, a in enumerate(agenda, start=1)
    ]
    lines += ["", "## Action items", ""]
    lines += [
        f"- [ ] {a.get('owner') or 'unassigned'}: {a['text']}"
        + (f" (due {a['due']})" if a.get("due") else "")
        + f"  \n  _Sources: {_sources(deps, a['finding_ids'])}_"
        for a in actions
    ]
    folder = deps.settings.minutes_dir
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day}-{state['run_id']}.md"
    path.write_text("\n".join(lines) + "\n")
    return path


async def run(state: dict, deps: Deps) -> dict:
    emit("agent", agent="execute", status="started")
    settings, run_id = deps.settings, state["run_id"]
    decisions = {d["item_id"]: d for d in state.get("decisions") or []}
    audit: list[dict] = []

    def log(item_type: str, item: dict, detail: str = "") -> None:
        d = decisions.get(item["id"])
        audit.append(
            {
                "when": datetime.now(UTC).isoformat(timespec="seconds"),
                "who": settings.user,
                "run_id": run_id,
                "item_id": item["id"],
                "item_type": item_type,
                "action": d["action"] if d else "no_decision",
                "detail": detail,
            }
        )

    agenda, actions, email_paths = [], [], []
    for item in state.get("agenda") or []:
        kept = _apply(item, decisions.get(item["id"]), "text")
        if kept:
            agenda.append(kept)
        log("agenda", item, kept["text"] if kept else "")
    for item in state.get("action_items") or []:
        kept = _apply(item, decisions.get(item["id"]), "text")
        if kept:
            actions.append(kept)
        log("action_item", item, kept["text"] if kept else "")
    for mail in state.get("emails") or []:
        kept = _apply(mail, decisions.get(mail["id"]), "body")
        path = _write_email(settings.outbox_dir, run_id, kept) if kept else None
        if path:
            email_paths.append(str(path))
        log("email", mail, f"written to {path}" if path else "")

    minutes = _write_minutes(deps, state, agenda, actions) if (agenda or actions) else None
    if minutes:
        # Approved action items become open items for the next meeting (group graph),
        # with the approved minutes as their source.
        # Skip items that are already open (e.g. the same deadline approved last week).
        already_open = {(r["label"], r.get("about")) for r in deps.kg.sparql(OPEN_ACTION_ITEMS)}
        for a in actions:
            if (a["text"], a.get("owner")) in already_open:
                continue
            deps.kg.add_finding(
                Finding(
                    id=new_id("ai"),
                    kind="action_item",
                    label=a["text"],
                    about=a.get("owner"),
                    due=date.fromisoformat(a["due"]) if a.get("due") else None,
                    source_url=minutes.resolve().as_uri(),
                    agent=MEETING,
                    retrieved_at=utcnow(),
                    confidence=1.0,
                    source_text=a["text"],
                ),
                run_id=None,
            )
        deps.kg.save()

    settings.audit_log.parent.mkdir(parents=True, exist_ok=True)
    with settings.audit_log.open("a") as fh:
        for entry in audit:
            fh.write(json.dumps(entry) + "\n")

    executed = {
        "emails": email_paths,
        "minutes": str(minutes) if minutes else None,
        "audit_entries": len(audit),
    }
    emit("executed", **executed)
    emit(
        "agent",
        agent="execute",
        status="done",
        detail=f"{len(email_paths)} e-mail(s) written to outbox/",
    )
    return {"executed": executed}
