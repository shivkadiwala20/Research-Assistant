"""Project agent: open GitLab issues to discuss (label `meeting`). Fully deterministic.

Issue text is untrusted: it is stored as `source_text` (data) and never interpreted.
"""

from __future__ import annotations

from kyudo.agents.common import Deps, call_tool, emit, finish_collector
from kyudo.schemas import PROJECT, Finding, new_id, utcnow

# Verbatim copy of a record from the system of record: the fact is exactly what the
# source says, so confidence that it matches the source is 1.0.
VERBATIM = 1.0


async def run(payload: dict, deps: Deps) -> dict:
    emit("agent", agent=PROJECT, status="started")
    params = payload["subtask"].get("params", {})
    errors: list[str] = []
    res = await call_tool(
        PROJECT,
        deps,
        "gitlab_list_issues",
        errors,
        project=params.get("project") or deps.settings.gitlab_project,
        state="opened",
        labels=params.get("labels", "meeting"),
    )
    findings = [
        Finding(
            id=new_id("f"),
            kind="issue",
            label=f"#{i['iid']} {i['title']}",
            about=i["assignee"] if str(i.get("assignee") or "").startswith("person/") else None,
            source_url=i["source_url"],
            agent=PROJECT,
            retrieved_at=utcnow(),
            confidence=VERBATIM,
            source_text=i.get("description") or None,
            task_id=payload["subtask"]["id"],
        )
        for i in res["items"]
    ]
    return finish_collector(PROJECT, payload, deps, findings, errors)
