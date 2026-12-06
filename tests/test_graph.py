"""Phase 4: Coordinator, parallel collectors (Send), Meeting + Communication, A2A log.

One full fake-LLM run is shared by the tests in this module (it is deterministic).
"""

import asyncio
from collections import Counter
from pathlib import Path

import pytest

from kyudo.config import load_settings
from kyudo.runtime import new_run_config, open_runtime
from kyudo.schemas import COLLECTORS
from tests.conftest import offline_env

GOAL = "Prepare Thursday's group meeting"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    settings = load_settings(env=offline_env(tmp_path_factory.mktemp("run")), env_file=None)

    async def go():
        async with open_runtime(settings) as rt:
            run_id, config, state = new_run_config(GOAL, settings)
            await rt.graph.ainvoke(state, config)
            snapshot = await rt.graph.aget_state(config)
            history = [s async for s in rt.graph.aget_state_history(config)]
            return rt.kg, run_id, snapshot.values, history

    kg, run_id, values, history = asyncio.run(go())
    return {"kg": kg, "run_id": run_id, "values": values, "history": history, "settings": settings}


def test_four_collectors_run_in_the_same_superstep(run):
    """C2: after the Coordinator, one checkpoint schedules all four collectors at once."""
    scheduled = [set(s.next) for s in run["history"]]
    assert set(COLLECTORS) in scheduled


def test_one_task_and_one_result_message_per_subtask(run):
    """C3: every delegation and every answer is a typed AgentMessage."""
    values = run["values"]
    subtask_ids = [st["id"] for st in values["plan"]["subtasks"]]
    assert len(subtask_ids) == 4
    per_task = Counter((m["task_id"], m["performative"]) for m in values["messages"])
    for tid in subtask_ids:
        assert per_task[(tid, "task")] == 1
        assert per_task[(tid, "result")] == 1
    tasks = [m for m in values["messages"] if m["performative"] == "task"]
    assert {m["recipient"] for m in tasks} >= set(COLLECTORS)
    assert all(m["sender"] == "coordinator" for m in tasks)


def test_every_finding_is_in_the_graph_with_provenance(run):
    """C4 + C5: findings live in the KG with source, agent, time and confidence."""
    findings = run["values"]["findings"]
    assert {f["agent"] for f in findings} == set(COLLECTORS)
    for f in findings:
        p = run["kg"].provenance(f["id"])
        assert p["source_url"] == f["source_url"]
        assert p["agent"] == f["agent"]
        assert 0 <= p["confidence"] <= 1
        assert [m["performative"] for m in p["messages"]][:1] == ["task"]


def test_collectors_find_the_scenario_facts(run):
    labels = " | ".join(f["label"] for f in run["values"]["findings"])
    for expected in (
        "#14",
        "#17",
        "Exercise sheet 5 due",
        "Thesis abstract due",
        "[FIXTURE] Provenance tracking",
    ):
        assert expected in labels
    assert "#21" not in labels  # no 'meeting' label
    assert "Exam registration" not in labels  # outside the 7-day window


def test_research_turns_relevance_ranking_into_confidence(run):
    papers = {
        f["label"]: f["confidence"] for f in run["values"]["findings"] if f["kind"] == "paper"
    }
    # fake ranking: 0.3 + 0.2 per topic word in the title ("provenance", "multi-agent")
    assert papers["[FIXTURE] Provenance tracking for multi-agent assistants"] == 0.7


def test_meeting_agenda_cites_findings_read_back_from_the_graph(run):
    """C4: the Meeting agent's agenda refers to finding ids that exist in the KG,
    including open action items from past minutes (group graph)."""
    kg, values = run["kg"], run["values"]
    cited = {fid for item in values["agenda"] for fid in item["finding_ids"]}
    assert cited and all(kg.finding(fid) for fid in cited)
    assert any(fid.startswith("ai-2026-12-03") for fid in cited)
    # the Meeting agent's deliberately unsourced item was drafted, then removed (phase 5)
    assert [r["text"] for r in values["removed_items"]] == ["Room 1/B201 booked for Thursday"]
    assert all(item["finding_ids"] for item in values["agenda"])


def test_reminders_go_only_to_group_members_and_ignore_injected_text(run):
    emails = run["values"]["emails"]
    recipients = {addr for e in emails for addr in e["to"]}
    assert recipients == {
        "phd.b@demo-lab.example",
        "postdoc.c@demo-lab.example",
        "student.d@demo-lab.example",
    }
    for e in emails:
        assert "exam answers" not in (e["subject"] + e["body"]).lower()


def test_llm_calls_are_logged_per_role(run):
    roles = {c["role"] for c in run["values"]["llm_calls"]}
    assert {"coordinator", "research", "meeting", "communication"} <= roles


def test_knowledge_graph_is_persisted_to_disk(run):
    assert Path(run["settings"].kg_path).exists()
