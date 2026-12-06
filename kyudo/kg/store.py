"""KnowledgeGraph: an rdflib Dataset with one named graph per run + a group graph.

Agents write findings here (with PROV-O provenance) and read them back with SPARQL.
That is what makes the graph the agents' shared memory: the Meeting agent never
gets the Research agent's output as prompt text, it queries the graph.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from pyshacl import validate as shacl_validate
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import PROV, RDF, RDFS, XSD

from kyudo.kg import queries
from kyudo.kg.namespaces import GROUP_GRAPH, KIND_CLASSES, KYUDO, PREFIXES, VERIFICATION
from kyudo.schemas import DISPLAY_NAMES, AgentMessage, Finding

SHAPES_PATH = Path(__file__).with_name("shapes.ttl")


class InvalidFinding(ValueError):
    """Raised when a finding fails the SHACL shape (e.g. it has no source)."""


@dataclass
class ValidationReport:
    conforms: bool
    text: str


def finding_iri(finding_id: str) -> URIRef:
    return KYUDO[f"finding/{finding_id}"]


def agent_iri(name: str) -> URIRef:
    return KYUDO[f"agent/{name}"]


def activity_iri(task_id: str) -> URIRef:
    return KYUDO[f"activity/{task_id}"]


def message_iri(message_id: str) -> URIRef:
    return KYUDO[f"message/{message_id}"]


def _py(term: Any) -> str | None:
    """SPARQL result term -> plain string (None when the variable is unbound)."""
    if term is None:
        return None
    if isinstance(term, Literal) and term.datatype == XSD.dateTime:
        return term.toPython().isoformat()
    return str(term)


class KnowledgeGraph:
    def __init__(self, path: Path | None = None, store: Any = "default"):
        self.path = path
        # default_union=True: a query without GRAPH { } sees all named graphs.
        self.ds = Dataset(store=store, default_union=True)
        for prefix, ns in PREFIXES.items():
            self.ds.bind(prefix, ns)
        self.shapes = Graph().parse(SHAPES_PATH, format="turtle")
        # Parallel agents may write at the same time; rdflib's memory store is not
        # thread-safe, so every write takes this lock.
        self._lock = threading.RLock()
        if path is not None and path.exists():
            self.ds.parse(path, format="trig")

    # --- graphs ---------------------------------------------------------------
    @staticmethod
    def run_graph(run_id: str) -> URIRef:
        return KYUDO[f"run/{run_id}"]

    def _graph(self, run_id: str | None) -> Graph:
        return self.ds.graph(self.run_graph(run_id) if run_id else GROUP_GRAPH)

    def save(self) -> None:
        if self.path is None:
            return
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            self.ds.serialize(destination=str(tmp), format="trig")
            tmp.replace(self.path)  # atomic: a crash never leaves half a file

    # --- validation -----------------------------------------------------------
    def validate(self, data: Graph) -> ValidationReport:
        conforms, _, text = shacl_validate(data, shacl_graph=self.shapes)
        return ValidationReport(conforms=bool(conforms), text=str(text))

    # --- writes ---------------------------------------------------------------
    def ensure_agent(self, name: str) -> URIRef:
        iri = agent_iri(name)
        g = self._graph(None)
        with self._lock:
            if (iri, RDF.type, PROV.SoftwareAgent) not in g:
                g.add((iri, RDF.type, PROV.SoftwareAgent))
                g.add((iri, RDFS.label, Literal(DISPLAY_NAMES.get(name, name))))
                g.add((iri, KYUDO.name, Literal(name)))
        return iri

    def finding_triples(self, f: Finding) -> Graph:
        """The RDF for one finding (built separately so SHACL can check it first)."""
        g = Graph()
        s = finding_iri(f.id)
        g.add((s, RDF.type, KYUDO.Finding))
        g.add((s, RDF.type, KIND_CLASSES[f.kind]))
        g.add((s, RDF.type, PROV.Entity))
        g.add((s, KYUDO.findingId, Literal(f.id)))
        g.add((s, KYUDO.kind, Literal(f.kind)))
        g.add((s, RDFS.label, Literal(f.label)))
        g.add((s, PROV.wasAttributedTo, agent_iri(f.agent)))
        g.add((s, PROV.generatedAtTime, Literal(f.retrieved_at, datatype=XSD.dateTime)))
        g.add((s, KYUDO.confidence, Literal(Decimal(str(f.confidence)), datatype=XSD.decimal)))
        g.add((s, KYUDO.verification, KYUDO.NotChecked))
        if f.source_url:
            g.add((s, PROV.wasDerivedFrom, URIRef(f.source_url)))
        if f.about:
            g.add((s, KYUDO.about, KYUDO[f.about]))
            g.add((s, KYUDO.aboutId, Literal(f.about)))
        if f.due:
            g.add((s, KYUDO.dueDate, Literal(f.due, datatype=XSD.date)))
        if f.source_text:
            g.add((s, KYUDO.sourceText, Literal(f.source_text[:2000])))
        if f.task_id:
            g.add((s, PROV.wasGeneratedBy, activity_iri(f.task_id)))
        if f.kind == "action_item":
            g.add((s, KYUDO.status, Literal("open")))
        return g

    def add_finding(self, f: Finding, run_id: str | None) -> URIRef:
        """Validate with SHACL, then store. Invalid findings never enter the graph."""
        triples = self.finding_triples(f)
        report = self.validate(triples)
        if not report.conforms:
            raise InvalidFinding(f"finding {f.id!r} refused by SHACL:\n{report.text}")
        self.ensure_agent(f.agent)
        g = self._graph(run_id)
        with self._lock:
            for t in triples:
                g.add(t)
            g.add((finding_iri(f.id), KYUDO.inRun, Literal(run_id or "group")))
        return finding_iri(f.id)

    def add_message(self, m: AgentMessage, run_id: str) -> URIRef:
        """Record an A2A message as a prov:Activity, so agent talk is auditable."""
        s = message_iri(m.id)
        g = self._graph(run_id)
        self.ensure_agent(m.sender)
        self.ensure_agent(m.recipient)
        with self._lock:
            g.add((s, RDF.type, KYUDO.AgentMessage))
            g.add((s, RDF.type, PROV.Activity))
            g.add((s, KYUDO.messageId, Literal(m.id)))
            g.add((s, KYUDO.sender, agent_iri(m.sender)))
            g.add((s, KYUDO.recipient, agent_iri(m.recipient)))
            g.add((s, KYUDO.senderName, Literal(m.sender)))
            g.add((s, KYUDO.recipientName, Literal(m.recipient)))
            g.add((s, PROV.wasAssociatedWith, agent_iri(m.sender)))
            g.add((s, KYUDO.performative, Literal(m.performative)))
            g.add((s, KYUDO.taskId, Literal(m.task_id)))
            g.add((s, PROV.startedAtTime, Literal(m.created_at, datatype=XSD.dateTime)))
            g.add((s, KYUDO.content, Literal(json.dumps(m.content, default=str)[:4000])))
            for fid in m.content.get("finding_ids", []) or []:
                g.add((s, KYUDO.concerns, finding_iri(fid)))
        return s

    def add_activity(self, task_id: str, agent: str, started_by: str, run_id: str) -> URIRef:
        """A delegated sub-task as prov:Activity, linked to the message that started it."""
        s = activity_iri(task_id)
        g = self._graph(run_id)
        self.ensure_agent(agent)
        with self._lock:
            g.add((s, RDF.type, PROV.Activity))
            g.add((s, KYUDO.taskId, Literal(task_id)))
            g.add((s, PROV.wasAssociatedWith, agent_iri(agent)))
            g.add((s, PROV.wasInformedBy, message_iri(started_by)))
        return s

    def set_verification(self, finding_id: str, status: str) -> None:
        s = finding_iri(finding_id)
        with self._lock:
            for g in self.ds.graphs():
                if (s, KYUDO.verification, None) in g:
                    g.set((s, KYUDO.verification, VERIFICATION[status]))

    def add_person(self, pid: str, name: str, email: str, role: str) -> None:
        s = KYUDO[pid]
        g = self._graph(None)
        with self._lock:
            g.add((s, RDF.type, KYUDO.Person))
            g.add((s, KYUDO.personId, Literal(pid)))
            g.add((s, RDFS.label, Literal(name)))
            g.add((s, KYUDO.email, Literal(email)))
            g.add((s, KYUDO.role, Literal(role)))

    def mark_seeded(self, source: str) -> None:
        with self._lock:
            self._graph(None).add((GROUP_GRAPH, KYUDO.seededFrom, Literal(source)))

    def is_seeded(self) -> bool:
        return (GROUP_GRAPH, KYUDO.seededFrom, None) in self._graph(None)

    # --- reads ----------------------------------------------------------------
    def sparql(self, query: str, **bindings: Any) -> list[dict[str, str | None]]:
        """Run a named query with bound variables; rows come back as plain dicts."""
        init = {
            k: (v if isinstance(v, URIRef | Literal) else Literal(v)) for k, v in bindings.items()
        }
        with self._lock:
            result = self.ds.query(query, initBindings=init)
            names = [str(v) for v in result.vars]
            return [{n: _py(row[n]) for n in names} for row in result]

    def finding(self, finding_id: str) -> dict | None:
        rows = self.sparql(queries.FINDING_BY_ID, fid=finding_id)
        return rows[0] if rows else None

    def has_source(self, finding_id: str) -> bool:
        row = self.finding(finding_id)
        return bool(row and row.get("source_url"))

    def provenance(self, finding_id: str) -> dict | None:
        """Everything the "Why?" panel shows for one fact."""
        row = self.finding(finding_id)
        if row is None:
            return None
        bindings: dict[str, Any] = {"f": finding_iri(finding_id)}
        bindings["task"] = Literal(row["task_id"] or "__none__")
        messages = self.sparql(queries.MESSAGE_CHAIN, **bindings)
        for m in messages:
            m["content"] = json.loads(m["content"]) if m["content"] else {}
        return {
            "finding_id": finding_id,
            "label": row["label"],
            "kind": row["kind"],
            "about": row["about"],
            "due": row["due"],
            "source_url": row["source_url"],
            "source_text": row["source_text"],
            "agent": row["agent"],
            "generated_at": row["generated_at"],
            "confidence": float(row["confidence"]),
            "verification": row["verification"],
            "task_id": row["task_id"],
            "messages": messages,
        }
