"""Phase 8b: Apache Jena Fuseki behind the same KnowledgeGraph interface.

Unit tests (always): store selection from settings, no network.
Live tests: only when KYUDO_FUSEKI_URL is set, e.g. after `docker compose up -d fuseki`:
    KYUDO_FUSEKI_URL=http://127.0.0.1:3030/ds uv run pytest tests/test_fuseki.py
They use fresh run ids, so they can run against a dataset that already has data.
"""

import asyncio
import dataclasses
import os
import uuid

import pytest
from rdflib.plugins.stores.sparqlstore import SPARQLUpdateStore

from kyudo.config import load_settings
from kyudo.kg import queries
from kyudo.kg.fuseki import open_kg
from kyudo.kg.store import InvalidFinding
from kyudo.runtime import new_run_config, open_runtime, resume_run
from tests.test_kg import deadline

FUSEKI_URL = os.environ.get("KYUDO_FUSEKI_URL")
live = pytest.mark.skipif(not FUSEKI_URL, reason="set KYUDO_FUSEKI_URL to test against Fuseki")


def test_the_file_store_is_the_default(settings):
    assert settings.kg_store == "file"
    kg = open_kg(settings)
    assert kg.path == settings.kg_path and not isinstance(kg.ds.store, SPARQLUpdateStore)


def test_fuseki_store_uses_the_query_and_update_endpoints():
    s = load_settings(
        env={"KG_STORE": "fuseki", "FUSEKI_URL": "http://fuseki.example:3030/ds/"}, env_file=None
    )
    kg = open_kg(s)
    assert isinstance(kg.ds.store, SPARQLUpdateStore)
    assert kg.ds.store.query_endpoint == "http://fuseki.example:3030/ds/sparql"
    assert kg.ds.store.update_endpoint == "http://fuseki.example:3030/ds/update"
    assert kg.path is None  # Fuseki persists the data itself; save() is a no-op


def test_unknown_store_is_rejected():
    with pytest.raises(ValueError, match="KG_STORE"):
        load_settings(env={"KG_STORE": "postgres"}, env_file=None)


@pytest.fixture
def fuseki_settings(settings):
    return dataclasses.replace(settings, kg_store="fuseki", fuseki_url=FUSEKI_URL)


@live
def test_findings_provenance_and_shacl_work_on_fuseki(fuseki_settings):
    kg = open_kg(fuseki_settings)
    run, fid = f"r-{uuid.uuid4().hex[:8]}", f"f-{uuid.uuid4().hex[:8]}"
    kg.add_finding(deadline(fid), run_id=run)
    rows = kg.sparql(queries.RUN_FINDINGS, run=kg.run_graph(run))
    assert [r["id"] for r in rows] == [fid] and rows[0]["due"] == "2026-12-11"
    assert kg.has_source(fid)
    kg.set_verification(fid, "Verified")
    p = kg.provenance(fid)
    assert p["verification"] == "Verified" and p["agent"] == "student"
    assert p["source_url"] == "https://gitlab.example/t.yaml" and p["confidence"] == 0.98
    with pytest.raises(InvalidFinding):
        kg.add_finding(deadline(f"f-{uuid.uuid4().hex[:8]}", source=None), run_id=run)


@live
def test_a_full_run_on_fuseki_survives_a_new_connection(fuseki_settings):
    async def go():
        async with open_runtime(fuseki_settings) as rt:
            run_id, config, state = new_run_config(
                "Prepare Thursday's group meeting", fuseki_settings
            )
            await rt.graph.ainvoke(state, config)
            draft = (await rt.graph.aget_state(config)).values
        async with open_runtime(fuseki_settings) as rt:  # fresh KG client, same Fuseki data
            decisions = [{"item_id": a["id"], "action": "approve"} for a in draft["agenda"]]
            await resume_run(rt.graph, run_id, decisions)
            fid = draft["agenda"][0]["finding_ids"][0]
            return draft, rt.kg.provenance(fid)

    draft, prov = asyncio.run(go())
    assert draft["agenda"] and prov["verification"] == "Verified" and prov["messages"]
