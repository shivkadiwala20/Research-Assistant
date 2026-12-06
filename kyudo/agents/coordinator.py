"""Coordinator: turns the user's goal into a Plan and delegates sub-tasks (A2A `task`).

It is the only agent that sees the goal. It reads the group context (group.yaml),
today's date and the calendar of the coming week, asks the LLM for a Plan, then sends
one `task` message per sub-task. The graph then fans out with Send (see graph.py).
"""

from __future__ import annotations

from datetime import date, timedelta

import yaml

from kyudo import fake_llm
from kyudo import messages as a2a
from kyudo.agents.common import Deps, call_tool, emit
from kyudo.llm import call_structured
from kyudo.prompts import DATA_RULES, wrap_untrusted
from kyudo.schemas import (
    COMMUNICATION,
    COORDINATOR,
    EVIDENCE_CHECKER,
    MEETING,
    Plan,
    new_id,
)

SYSTEM = f"""You are the Coordinator of Kyudo, an assistant for a university research group.
Break the user's goal into sub-tasks for these specialist agents:
- research: find recent papers.
  params: {{"topics": [list of short topic strings], "max_results": 3}}
- project: open GitLab issues for the meeting.
  params: {{"project": "<namespace/project>", "labels": "meeting"}}
- teaching: course deadlines soon. params: {{"days": 7}}
- student: thesis milestones soon. params: {{"days": 10}}
Rules:
- Preparing a group meeting needs ALL FOUR agents: papers, open issues, the teaching
  deadlines and the students' thesis milestones are all discussed in the meeting.
- For other goals, use only the agents that help. Use each agent at most once.
- research topics: one entry per project topic in the group context, copied exactly.
- project: use the gitlab_project from the group context.
- Give a one-sentence rationale.
{DATA_RULES}"""

# The drafting agents are delegated to as well, so every agent's work starts with a task.
DRAFT_TASKS = {
    MEETING: "Draft the agenda and action items from the knowledge graph.",
    COMMUNICATION: "Draft reminder e-mails for people with deadlines soon.",
    EVIDENCE_CHECKER: "Check that every draft item is backed by a sourced finding.",
}


def meeting_date(today: str, events: list[dict]) -> str:
    """The group meeting from the calendar, else the next Thursday."""
    for ev in events:
        if "group meeting" in ev.get("summary", "").lower():
            return ev["start"][:10]
    d = date.fromisoformat(today)
    return (d + timedelta(days=(3 - d.weekday()) % 7)).isoformat()


async def run(state: dict, deps: Deps) -> dict:
    emit("agent", agent=COORDINATOR, status="started")
    settings, run_id, today = deps.settings, state["run_id"], state["today"]
    group = yaml.safe_load((settings.fixtures_dir / "group.yaml").read_text())
    errors: list[str] = []
    week_end = (date.fromisoformat(today) + timedelta(days=7)).isoformat()
    calendar = await call_tool(
        COORDINATOR, deps, "calendar_events", errors, start=today, end=week_end
    )

    data = {
        "goal": state["goal"],
        "today": today,
        "weekday": date.fromisoformat(today).strftime("%A"),
        "group": {
            "name": group["name"],
            "gitlab_project": group["gitlab_project"],
            "projects": [{"id": p["id"], "topic": p["topic"]} for p in group["projects"]],
            "people": [
                {"id": p["id"], "name": p["name"], "role": p["role"]} for p in group["people"]
            ],
        },
        "calendar": [{"summary": e["summary"], "start": e["start"]} for e in calendar["items"]],
    }
    result = await call_structured(
        COORDINATOR,
        Plan,
        [("system", SYSTEM), ("human", wrap_untrusted("input", data))],
        settings,
    )
    plan = result.value
    if plan is None:
        # The model failed twice. A rule-based plan keeps the demo honest and running;
        # the failure is visible in llm_calls and in the event log.
        emit(
            "agent",
            agent=COORDINATOR,
            status="error",
            detail="LLM plan invalid twice; using the rule-based default plan",
        )
        plan = Plan.model_validate(fake_llm.coordinator(data))

    # Our ids, not the model's: unique across runs, and one sub-task per agent.
    seen: set[str] = set()
    subtasks = []
    for st in plan.subtasks:
        if st.agent in seen:
            continue
        seen.add(st.agent)
        subtasks.append(st.model_copy(update={"id": new_id("task")}))
    plan = plan.model_copy(update={"subtasks": subtasks, "goal": state["goal"]})

    msgs, task_message_ids = [], {}
    for st in plan.subtasks:
        m = a2a.task(st.agent, st.id, st.instruction, st.params)
        msgs.append(m)
        task_message_ids[st.id] = m.id
    draft_tasks = {}
    for agent, instruction in DRAFT_TASKS.items():
        tid = new_id("task")
        m = a2a.task(agent, tid, instruction, {})
        msgs.append(m)
        draft_tasks[agent] = tid
        task_message_ids[tid] = m.id

    recorded = a2a.record(deps.kg, run_id, msgs)
    for m in msgs:  # each delegated sub-task is a prov:Activity started by its message
        deps.kg.add_activity(m.task_id, agent=m.recipient, started_by=m.id, run_id=run_id)
    deps.kg.save()

    emit("plan", plan=plan.model_dump(mode="json"))
    emit(
        "agent",
        agent=COORDINATOR,
        status="done",
        detail=f"{len(plan.subtasks)} sub-tasks delegated",
    )
    return {
        "plan": plan.model_dump(mode="json"),
        "meeting_date": meeting_date(today, calendar["items"]),
        "task_message_ids": task_message_ids,
        "draft_tasks": draft_tasks,
        "messages": recorded,
        "llm_calls": result.calls,
        "errors": errors,
    }
