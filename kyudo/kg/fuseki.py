"""Phase 8b: Apache Jena Fuseki as a drop-in knowledge-graph store.

`KnowledgeGraph` already takes an rdflib store, so Fuseki needs no second implementation:
rdflib's SPARQLUpdateStore turns every add/remove into SPARQL 1.1 Update (INSERT DATA in
the named graph) and every query into an HTTP request to the Fuseki query endpoint.
The rest (SHACL before insert, PROV-O, named queries) is the same code path.
"""

from __future__ import annotations

from rdflib.plugins.stores.sparqlstore import SPARQLUpdateStore

from kyudo.config import Settings
from kyudo.kg.store import KnowledgeGraph


def fuseki_store(dataset_url: str) -> SPARQLUpdateStore:
    base = dataset_url.rstrip("/")
    return SPARQLUpdateStore(
        query_endpoint=f"{base}/sparql",
        update_endpoint=f"{base}/update",
        context_aware=True,  # named graphs: one per run + the group graph
        autocommit=True,  # each write is sent at once; no local transaction buffer
    )


def open_kg(settings: Settings) -> KnowledgeGraph:
    """The knowledge graph the settings ask for (default: local rdflib + TriG file)."""
    if settings.kg_store == "fuseki":
        return KnowledgeGraph(path=None, store=fuseki_store(settings.fuseki_url))
    return KnowledgeGraph(settings.kg_path)
