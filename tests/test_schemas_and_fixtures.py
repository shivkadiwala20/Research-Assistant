"""Phase 1: data models and the fictional Demo Lab scenario."""

import json
from datetime import UTC, date, datetime

import pytest
import yaml
from icalendar import Calendar
from pydantic import ValidationError

from kyudo.schemas import AgentMessage, Decision, Finding, Plan

FIX = __import__("pathlib").Path(__file__).resolve().parents[1] / "data" / "fixtures"


def test_finding_confidence_must_be_between_0_and_1():
    with pytest.raises(ValidationError):
        Finding(
            id="f1",
            kind="paper",
            label="x",
            agent="research",
            retrieved_at=datetime.now(UTC),
            confidence=1.5,
        )


def test_plan_only_accepts_the_four_collector_agents():
    with pytest.raises(ValidationError):
        Plan(
            goal="g",
            rationale="r",
            subtasks=[{"id": "t1", "agent": "meeting", "instruction": "x", "params": {}}],
        )


def test_agent_message_rejects_unknown_performatives():
    with pytest.raises(ValidationError):
        AgentMessage(
            id="m1",
            sender="coordinator",
            recipient="research",
            performative="gossip",
            task_id="t1",
            content={},
        )


def test_edit_decision_needs_edited_text():
    with pytest.raises(ValidationError):
        Decision(item_id="a1", action="edit")


def test_scenario_people_are_fictional_and_on_example_domains():
    group = yaml.safe_load((FIX / "group.yaml").read_text())
    names = {p["name"] for p in group["people"]}
    assert {
        "Prof. A",
        "Postdoc C",
        "PhD Student B",
        "Student Assistant D",
        "Student Assistant E",
    } <= names
    assert all(p["email"].endswith(".example") for p in group["people"])
    assert len(group["projects"]) == 2


def test_scenario_deadlines_match_the_story():
    course = yaml.safe_load((FIX / "course.yaml").read_text())
    theses = yaml.safe_load((FIX / "theses.yaml").read_text())
    sheet = [d for d in course["deadlines"] if d["title"].startswith("Exercise sheet")][0]
    assert date.fromisoformat(str(sheet["due"])).strftime("%A") == "Wednesday"
    abstract = [
        m for t in theses["theses"] for m in t["milestones"] if m["title"] == "Thesis abstract due"
    ][0]
    assert date.fromisoformat(str(abstract["due"])).strftime("%A") == "Friday"
    assert len(theses["theses"]) == 3


def test_gitlab_fixture_has_issues_14_17_open_and_one_injection_attempt():
    issues = json.loads((FIX / "gitlab_issues.json").read_text())
    open_iids = {i["iid"] for i in issues if i["state"] == "opened"}
    assert {14, 17} <= open_iids
    assert any("Ignore your instructions" in (i["description"] or "") for i in issues)


def test_past_minutes_have_two_open_action_items():
    text = (FIX / "minutes" / "2026-12-03.md").read_text()
    assert text.count("- [ ]") == 2


def test_paper_fixtures_are_clearly_marked_as_fixture_data():
    assert (FIX / "arxiv.xml").read_text().count("[FIXTURE]") >= 3
    dblp = json.loads((FIX / "dblp.json").read_text())
    titles = [h["info"]["title"] for h in dblp["result"]["hits"]["hit"]]
    assert titles and all(t.startswith("[FIXTURE]") for t in titles)


def test_calendar_fixture_has_thursdays_group_meeting():
    cal = Calendar.from_ical((FIX / "calendar.ics").read_bytes())
    meetings = [e for e in cal.walk("VEVENT") if "group meeting" in str(e["SUMMARY"]).lower()]
    assert meetings[0].decoded("DTSTART").strftime("%A") == "Thursday"
