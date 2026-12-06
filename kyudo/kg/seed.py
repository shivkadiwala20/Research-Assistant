"""Load long-lived group facts (people, open action items from past minutes) once.

This is deterministic file reading, not an agent: the group roster and old minutes
are configuration-like data that every run needs, so they go into the group graph
at startup. Open action items are stored as findings with provenance, so items the
Meeting agent builds on them pass the Evidence Checker like any other fact.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, time
from pathlib import Path

import yaml

from kyudo.kg.store import KnowledgeGraph
from kyudo.schemas import MEETING, Finding

# "- [ ] person/phd-b: Share the draft thesis abstract with Prof. A"
_OPEN_ITEM = re.compile(r"^- \[ \] (?P<owner>person/[\w-]+): (?P<text>.+)$")


def seed_group(kg: KnowledgeGraph, fixtures_dir: Path) -> None:
    if kg.is_seeded():
        return
    group = yaml.safe_load((fixtures_dir / "group.yaml").read_text())
    for p in group["people"]:
        kg.add_person(p["id"], p["name"], p["email"], p["role"])

    minutes_url = group["minutes_url"].rstrip("/")
    for path in sorted((fixtures_dir / "minutes").glob("*.md")):
        meeting_day = datetime.combine(
            datetime.strptime(path.stem, "%Y-%m-%d").date(), time(12, 0), tzinfo=UTC
        )
        for n, line in enumerate(path.read_text().splitlines(), start=1):
            m = _OPEN_ITEM.match(line.strip())
            if not m:
                continue
            kg.add_finding(
                Finding(
                    id=f"ai-{path.stem}-{n}",
                    kind="action_item",
                    label=m["text"],
                    about=m["owner"],
                    source_url=f"{minutes_url}/{path.name}",
                    agent=MEETING,  # written by the Meeting agent at that past meeting
                    retrieved_at=meeting_day,
                    confidence=1.0,  # copied verbatim from the minutes
                    source_text=line.strip(),
                ),
                run_id=None,
            )
    kg.mark_seeded(str(fixtures_dir / "group.yaml"))
    kg.save()
