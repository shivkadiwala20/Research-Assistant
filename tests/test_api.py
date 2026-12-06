"""Phase 6: the FastAPI app, driven through TestClient (no network, fake LLM)."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kyudo.api import create_app

GOAL = "Prepare Thursday's group meeting"


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def wait_for(client, run_id: str, status: str, timeout: float = 30) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/runs/{run_id}").json()
        if body["status"] == status:
            return body
        if body["status"] == "error":
            raise AssertionError(body)
        time.sleep(0.1)
    raise AssertionError(f"run did not reach {status}: {body}")


def sse_events(client, run_id: str, start: int = 0) -> list[dict]:
    with client.stream("GET", f"/runs/{run_id}/events", params={"start": start}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        text = r.read().decode()
    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:")]


def test_index_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Kyudo" in r.text and "<script>" in r.text


def test_run_streams_events_and_pauses_with_a_draft(client, settings):
    run_id = client.post("/runs", json={"goal": GOAL}).json()["run_id"]
    body = wait_for(client, run_id, "awaiting_approval")
    assert body["draft"]["agenda"] and body["draft"]["emails"]
    assert body["draft"]["removed_items"][0]["text"] == "Room 1/B201 booked for Thursday"
    assert body["metrics"]["llm_calls"] >= 4
    assert not list(Path(settings.outbox_dir).glob("*.eml"))

    events = sse_events(client, run_id)
    types = [e["type"] for e in events]
    assert "plan" in types and "message" in types
    assert types[-1] == "awaiting_approval"
    started = {e["agent"] for e in events if e["type"] == "agent" and e["status"] == "started"}
    assert started >= {
        "coordinator",
        "research",
        "project",
        "teaching",
        "student",
        "meeting",
        "communication",
        "evidence_checker",
    }


def test_decision_resumes_the_run_and_writes_the_outbox(client, settings):
    run_id = client.post("/runs", json={"goal": GOAL}).json()["run_id"]
    draft = wait_for(client, run_id, "awaiting_approval")["draft"]
    decisions = [{"item_id": e["id"], "action": "approve"} for e in draft["emails"]]
    r = client.post(f"/runs/{run_id}/decision", json=decisions)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done"
    written = r.json()["executed"]["emails"]
    assert len(written) == len(draft["emails"])
    assert all(Path(p).exists() for p in written)
    later = sse_events(client, run_id, start=0)
    assert later[-1]["type"] == "done"


def test_decision_is_validated_and_only_accepted_while_waiting(client):
    run_id = client.post("/runs", json={"goal": GOAL}).json()["run_id"]
    draft = wait_for(client, run_id, "awaiting_approval")["draft"]
    item = draft["agenda"][0]["id"]
    bad = client.post(f"/runs/{run_id}/decision", json=[{"item_id": item, "action": "edit"}])
    assert bad.status_code == 422  # an edit needs edited_text
    ok = client.post(f"/runs/{run_id}/decision", json=[{"item_id": item, "action": "reject"}])
    assert ok.status_code == 200
    again = client.post(f"/runs/{run_id}/decision", json=[])
    assert again.status_code == 409


def test_provenance_endpoint_powers_the_why_panel(client):
    run_id = client.post("/runs", json={"goal": GOAL}).json()["run_id"]
    draft = wait_for(client, run_id, "awaiting_approval")["draft"]
    fid = draft["agenda"][0]["finding_ids"][0]
    p = client.get(f"/provenance/{fid}").json()
    for key in ("source_url", "agent", "generated_at", "confidence", "verification", "messages"):
        assert key in p
    assert p["verification"] == "Verified"
    assert client.get("/provenance/f-doesnotexist").status_code == 404


def test_unknown_run_is_404(client):
    assert client.get("/runs/run-nope").status_code == 404
