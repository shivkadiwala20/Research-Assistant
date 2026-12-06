"""Phase 2: knowledge graph (C4) and provenance (C5)."""

from datetime import UTC, date, datetime

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import PROV, RDF

from kyudo.kg import queries
from kyudo.kg.namespaces import KYUDO
from kyudo.kg.seed import seed_group
from kyudo.kg.store import InvalidFinding, KnowledgeGraph
from kyudo.schemas import AgentMessage, Finding

T0 = datetime(2026, 12, 7, 9, 14, tzinfo=UTC)


def deadline(fid: str = "f-abstract", source: str | None = "https://gitlab.example/t.yaml"):
    return Finding(
        id=fid,
        kind="milestone",
        label="Thesis abstract due",
        about="person/phd-b",
        due=date(2026, 12, 11),
        source_url=source,
        agent="student",
        retrieved_at=T0,
        confidence=0.98,
        source_text="Thesis abstract due: 2026-12-11",
        task_id="task-1",
    )


def test_a_finding_without_a_source_is_refused_by_shacl(tmp_path):
    kg = KnowledgeGraph(tmp_path / "kg.trig")
    with pytest.raises(InvalidFinding, match="wasDerivedFrom"):
        kg.add_finding(deadline(source=None), run_id="r1")
    assert kg.finding(deadline().id) is None


def test_shapes_require_time_agent_and_confidence_in_range(tmp_path):
    kg = KnowledgeGraph(tmp_path / "kg.trig")
    g = Graph()
    f = URIRef(KYUDO["finding/bad"])
    g.add((f, RDF.type, KYUDO.Finding))
    g.add((f, PROV.wasDerivedFrom, URIRef("https://example.org/src")))
    g.add((f, KYUDO.confidence, Literal(1.7)))
    report = kg.validate(g)
    assert not report.conforms
    for missing in ("wasAttributedTo", "generatedAtTime", "confidence"):
        assert missing in report.text


def test_sparql_returns_only_the_findings_of_one_run(tmp_path):
    kg = KnowledgeGraph(tmp_path / "kg.trig")
    kg.add_finding(deadline("f-1"), run_id="r1")
    kg.add_finding(deadline("f-2"), run_id="r2")
    rows = kg.sparql(queries.RUN_FINDINGS, run=kg.run_graph("r1"))
    assert [r["id"] for r in rows] == ["f-1"]
    assert rows[0]["due"] == "2026-12-11"
    assert rows[0]["agent"] == "student"


def test_provenance_returns_source_agent_time_confidence_verification_and_messages(tmp_path):
    kg = KnowledgeGraph(tmp_path / "kg.trig")
    task = AgentMessage(
        sender="coordinator",
        recipient="student",
        performative="task",
        task_id="task-1",
        content={"instruction": "milestones"},
        created_at=T0,
    )
    result = AgentMessage(
        sender="student",
        recipient="coordinator",
        performative="result",
        task_id="task-1",
        content={"finding_ids": ["f-abstract"]},
        created_at=T0.replace(minute=15),
    )
    kg.add_message(task, run_id="r1")
    kg.add_activity("task-1", agent="student", started_by=task.id, run_id="r1")
    kg.add_finding(deadline(), run_id="r1")
    kg.add_message(result, run_id="r1")
    kg.set_verification("f-abstract", "Verified")

    p = kg.provenance("f-abstract")
    assert p["source_url"] == "https://gitlab.example/t.yaml"
    assert p["agent"] == "student"
    assert p["generated_at"] == "2026-12-07T09:14:00+00:00"
    assert p["confidence"] == 0.98
    assert p["verification"] == "Verified"
    assert [m["performative"] for m in p["messages"]] == ["task", "result"]
    assert p["messages"][0]["sender"] == "coordinator"


def test_graph_survives_save_and_load(tmp_path):
    path = tmp_path / "kg.trig"
    kg = KnowledgeGraph(path)
    kg.add_finding(deadline(), run_id="r1")
    kg.save()
    again = KnowledgeGraph(path)
    assert again.finding("f-abstract")["label"] == "Thesis abstract due"
    assert again.has_source("f-abstract")


def test_seeding_loads_people_and_two_open_action_items_once(tmp_path, settings):
    kg = KnowledgeGraph(tmp_path / "kg.trig")
    seed_group(kg, settings.fixtures_dir)
    seed_group(kg, settings.fixtures_dir)  # idempotent
    people = kg.sparql(queries.PEOPLE)
    assert len(people) == 5
    open_items = kg.sparql(queries.OPEN_ACTION_ITEMS)
    assert len(open_items) == 2
    assert all(i["source_url"].endswith("2026-12-03.md") for i in open_items)
