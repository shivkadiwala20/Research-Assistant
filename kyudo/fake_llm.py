"""Deterministic answers for the FakeLLM, one function per agent role.

Each responder gets the JSON the agent put into its prompt's <data> block and
returns what a well-behaved model would return. They are deliberately simple and
rule-based so tests are exact. The Meeting responder also adds one item with NO
source ("Room 1/B201 booked for Thursday") so the Evidence Checker has something
to remove in the demo (section 12 of the build prompt).
"""

from __future__ import annotations

from datetime import date
from typing import Any

UNSOURCED_DEMO_ITEM = "Room 1/B201 booked for Thursday"


def coordinator(data: dict[str, Any]) -> dict:
    """Plan: one sub-task per collector, parameters taken from the group context."""
    group = data["group"]
    topics = [p["topic"] for p in group["projects"]]
    return {
        "goal": data["goal"],
        "rationale": (
            "A group meeting needs recent papers on the group's topics, open GitLab "
            "issues, teaching deadlines and thesis milestones before the meeting."
        ),
        "subtasks": [
            {
                "id": "t1",
                "agent": "research",
                "instruction": "Find recent papers on the group's project topics.",
                "params": {"topics": topics, "max_results": 3},
            },
            {
                "id": "t2",
                "agent": "project",
                "instruction": "List open GitLab issues labelled 'meeting'.",
                "params": {"project": group["gitlab_project"], "labels": "meeting"},
            },
            {
                "id": "t3",
                "agent": "teaching",
                "instruction": "List course deadlines in the next 7 days.",
                "params": {"days": 7},
            },
            {
                "id": "t4",
                "agent": "student",
                "instruction": "List thesis milestones due in the next 10 days.",
                "params": {"days": 10},
            },
        ],
    }


def research(data: dict[str, Any]) -> dict:
    """Relevance = share of topic words that appear in the title (0.3 floor)."""
    words = {w.lower() for t in data["topics"] for w in t.split() if len(w) > 3}
    scores = []
    for paper in data["papers"]:
        title = paper["title"].lower()
        hits = sum(1 for w in words if w in title)
        scores.append({"paper_id": paper["id"], "relevance": round(min(1.0, 0.3 + 0.2 * hits), 2)})
    return {"papers": scores}


def meeting(data: dict[str, Any]) -> dict:
    """Group findings into agenda items; one action item per near deadline."""
    findings = data["findings"]
    by_kind: dict[str, list[dict]] = {}
    for f in findings:
        by_kind.setdefault(f["kind"], []).append(f)

    agenda: list[dict] = []
    if by_kind.get("action_item"):
        items = by_kind["action_item"]
        agenda.append(
            {
                "text": "Follow up on open action items from the last meeting: "
                + "; ".join(f["label"] for f in items),
                "finding_ids": [f["id"] for f in items],
            }
        )
    if by_kind.get("issue"):
        items = by_kind["issue"]
        agenda.append(
            {
                "text": "Open GitLab issues: " + "; ".join(f["label"] for f in items),
                "finding_ids": [f["id"] for f in items],
            }
        )
    deadlines = by_kind.get("deadline", []) + by_kind.get("milestone", [])
    if deadlines:
        agenda.append(
            {
                "text": "Deadlines this week: "
                + "; ".join(f"{f['label']} ({f['due']})" for f in deadlines),
                "finding_ids": [f["id"] for f in deadlines],
            }
        )
    if by_kind.get("paper"):
        top = sorted(by_kind["paper"], key=lambda f: -f["confidence"])[:3]
        agenda.append(
            {
                "text": "New related papers: " + "; ".join(f["label"] for f in top),
                "finding_ids": [f["id"] for f in top],
            }
        )
    # Deliberately unsourced, so the Evidence Checker can show "no source, no statement".
    agenda.append({"text": UNSOURCED_DEMO_ITEM, "finding_ids": []})

    action_items = [
        {
            "text": f"{f['label']} (due {f['due']})",
            "finding_ids": [f["id"]],
            "owner": f.get("about"),
            "due": f["due"],
        }
        for f in deadlines
    ]
    return {"agenda": agenda, "action_items": action_items}


def communication(data: dict[str, Any]) -> dict:
    """One reminder per person who owns a deadline or milestone."""
    people = {p["id"]: p for p in data["people"]}
    per_person: dict[str, list[dict]] = {}
    for f in data["findings"]:
        if f["kind"] in ("deadline", "milestone") and f.get("about") in people:
            per_person.setdefault(f["about"], []).append(f)
    emails = []
    for person_id, items in per_person.items():
        name = people[person_id]["name"]
        lines = "\n".join(
            f"- {f['label']}: due {date.fromisoformat(f['due']).strftime('%A %d %B')}"
            for f in items
        )
        emails.append(
            {
                "to_person_ids": [person_id],
                "subject": f"Reminder before Thursday's group meeting ({len(items)} due soon)",
                "body": f"Dear {name},\n\nA short reminder of what is due soon:\n{lines}\n\n"
                "Best regards,\nKyudo (on behalf of Demo Lab)",
                "finding_ids": [f["id"] for f in items],
            }
        )
    return {"emails": emails}


FAKE_RESPONDERS = {
    "coordinator": coordinator,
    "research": research,
    "meeting": meeting,
    "communication": communication,
}
