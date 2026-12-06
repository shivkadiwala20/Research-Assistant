"""Pydantic v2 data models shared by every agent.

Graph state stores these as plain dicts (`model_dump(mode="json")`) so the SQLite
checkpoint never has to unpickle Python classes; we validate with these models at
every boundary (LLM output, API input, KG input).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

# --- agent names: used verbatim in code, logs, the KG and the UI -----------------
COORDINATOR = "coordinator"
RESEARCH = "research"
PROJECT = "project"
TEACHING = "teaching"
STUDENT = "student"
MEETING = "meeting"
COMMUNICATION = "communication"
EVIDENCE_CHECKER = "evidence_checker"
HUMAN = "human"

COLLECTORS = (RESEARCH, PROJECT, TEACHING, STUDENT)
SPECIALISTS = (*COLLECTORS, MEETING, COMMUNICATION, EVIDENCE_CHECKER)  # the 7 agents

DISPLAY_NAMES = {
    COORDINATOR: "Coordinator",
    RESEARCH: "Research agent",
    PROJECT: "Project agent",
    TEACHING: "Teaching agent",
    STUDENT: "Student agent",
    MEETING: "Meeting agent",
    COMMUNICATION: "Communication agent",
    EVIDENCE_CHECKER: "Evidence Checker",
    HUMAN: "Human",
}

CollectorName = Literal["research", "project", "teaching", "student"]
FindingKind = Literal["paper", "issue", "deadline", "milestone", "action_item"]
Performative = Literal["task", "result", "source_request", "source_response", "rejected"]


def new_id(prefix: str) -> str:
    """Short random id like 'f-3fa2c1d0'. Short because people read them in the UI."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def utcnow() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


# --- planning ---------------------------------------------------------------------
class SubTask(BaseModel):
    id: str
    agent: CollectorName
    instruction: str
    params: dict = Field(default_factory=dict)


class Plan(BaseModel):
    goal: str
    subtasks: list[SubTask]
    rationale: str


# --- facts ------------------------------------------------------------------------
class Finding(BaseModel):
    """One fact an agent found, with everything needed for provenance (C5)."""

    id: str
    kind: FindingKind
    label: str
    about: str | None = None  # e.g. "person/phd-b", "project/kyudo-demo"
    due: date | None = None
    source_url: str | None = None
    agent: str
    retrieved_at: datetime
    confidence: float = Field(ge=0.0, le=1.0)
    source_text: str | None = None  # the raw text the fact was taken from
    task_id: str | None = None  # the delegated sub-task (prov:Activity) that produced it


# --- drafts -----------------------------------------------------------------------
class AgendaItem(BaseModel):
    id: str
    text: str
    finding_ids: list[str] = Field(default_factory=list)
    owner: str | None = None
    drafted_by: str = MEETING
    flag: str | None = None  # set by the Evidence Checker when the user should look twice


class ActionItem(BaseModel):
    id: str
    text: str
    finding_ids: list[str] = Field(default_factory=list)
    owner: str | None = None
    due: date | None = None
    drafted_by: str = MEETING
    flag: str | None = None


class EmailDraft(BaseModel):
    id: str
    to: list[str]
    subject: str
    body: str
    finding_ids: list[str] = Field(default_factory=list)
    drafted_by: str = COMMUNICATION
    flag: str | None = None


class RemovedItem(BaseModel):
    item_id: str
    item_type: Literal["agenda", "action_item", "email"]
    text: str
    reason: str


# --- A2A control channel ----------------------------------------------------------
class AgentMessage(BaseModel):
    """One message between two named agents (C3). Also stored as a prov:Activity."""

    id: str = Field(default_factory=lambda: new_id("m"))
    sender: str
    recipient: str
    performative: Performative
    task_id: str
    content: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utcnow)


# --- human-in-the-loop ------------------------------------------------------------
class Decision(BaseModel):
    item_id: str
    action: Literal["approve", "edit", "reject"]
    edited_text: str | None = None

    @model_validator(mode="after")
    def _edit_needs_text(self) -> Decision:
        if self.action == "edit" and not (self.edited_text or "").strip():
            raise ValueError("an 'edit' decision needs edited_text")
        return self


# --- what the LLM is asked to return (code adds ids, owners are checked) -----------
class PaperScore(BaseModel):
    paper_id: str
    relevance: float = Field(ge=0.0, le=1.0)


class PaperRanking(BaseModel):
    papers: list[PaperScore]


class ProposedAgendaItem(BaseModel):
    text: str
    finding_ids: list[str] = Field(default_factory=list)
    owner: str | None = None


class ProposedActionItem(BaseModel):
    text: str
    finding_ids: list[str] = Field(default_factory=list)
    owner: str | None = None
    due: date | None = None


class AgendaProposal(BaseModel):
    agenda: list[ProposedAgendaItem]
    action_items: list[ProposedActionItem] = Field(default_factory=list)


class ProposedEmail(BaseModel):
    to_person_ids: list[str]
    subject: str
    body: str
    finding_ids: list[str] = Field(default_factory=list)


class EmailProposal(BaseModel):
    emails: list[ProposedEmail]


class SourceCheck(BaseModel):
    """Evidence Checker's LLM step: does the sentence match its source text?"""

    supported: bool
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str
