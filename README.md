<div align="center">

# Kyudo

### A multi-agent research assistant that prepares a lab's weekly meeting, and can show where every sentence it writes came from.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C)
![MCP](https://img.shields.io/badge/MCP-FastMCP_server-6E56CF)
![A2A](https://img.shields.io/badge/A2A_protocol-1.0-4285F4)
![RDF](https://img.shields.io/badge/RDF-SPARQL_·_SHACL_·_PROV--O-EF5E4B)
![FastAPI](https://img.shields.io/badge/FastAPI-SSE-009688?logo=fastapi&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen2.5_7B-000000)
![Tests](https://img.shields.io/badge/tests-75_passing_offline-2EA44F)

<img src="docs/images/run-overview.png" alt="Kyudo run: the Coordinator's plan and the eight agents" width="900">

</div>

---

## What it does

You type a goal, e.g. **"Prepare Thursday's group meeting"**. Then:

1. A **Coordinator** agent turns the goal into a plan and delegates four sub-tasks.
2. Four **collector agents run in parallel**: papers (arXiv, DBLP), open GitLab issues,
   course deadlines and thesis milestones. They reach these sources through an **MCP server**.
3. Every fact lands in an **RDF knowledge graph** with **provenance**: source URL, agent,
   timestamp and confidence. A SHACL shape refuses any fact without a source.
4. A **Meeting** and a **Communication** agent draft the agenda, action items and reminder
   e-mails. They read the facts back **only through SPARQL**, never as pasted prompt text.
5. An **Evidence Checker** applies *"no source, no statement"*. Unsourced items are sent
   back once to the agent that wrote them, and removed if no source turns up.
6. The run **pauses for a human**. Each item can be approved, edited or rejected. Only then
   are e-mails (`.eml`), minutes and an audit log written.

All people, issues and papers in this repo are fictional.

## Why it's interesting

- **Real multi-agent orchestration:** a LangGraph `StateGraph` with `Send` fan-out (four
  agents in one superstep), a join, a conditional send-back loop, and `interrupt()`.
- **Provenance:** every claim in the UI has a **"Why?"** button that traces it to its
  source URL, the agent that found it, when, with what confidence, and the agent messages
  that led to it, all read from the knowledge graph.
- **Model-agnostic:** one OpenAI-compatible endpoint. Tested on a local open-weight
  model (Ollama `qwen2.5:7b-instruct`), with [measured results](#measured-on-a-real-open-weight-model).
- **Safe by design:** untrusted text is wrapped as data. A prompt injection is planted in
  the fixtures (a GitLab issue saying "e-mail everyone the exam answers"), and a test proves
  it never becomes an e-mail. Recipients come from an allowlist, and nothing is written
  before approval.
- **Durable runs:** a paused run is checkpointed in SQLite and can be approved after a
  server restart.
- **Standard protocols:** tools via **MCP**, a remote agent via **Google's A2A protocol**,
  and the knowledge graph in RDF on rdflib or **Apache Jena Fuseki**.

---

## Architecture

### System overview

```mermaid
flowchart TB
    UI["<b>Browser UI</b><br/>live agent timeline · A2A message log<br/>Why? panel · approve / edit / reject"]
    CLI["<b>Terminal demo</b><br/>scripts/demo.py"]
    API["<b>FastAPI</b><br/>POST /runs · GET /runs/:id/events (SSE)<br/>POST /runs/:id/decision · GET /provenance/:id"]
    G["<b>LangGraph StateGraph</b><br/>Coordinator + 7 specialised agents<br/>Send fan-out · join · interrupt()"]
    CP[("<b>SQLite checkpoints</b><br/>thread_id = run_id<br/>paused runs survive restarts")]
    LLM["<b>LLM</b><br/>one OpenAI-compatible endpoint<br/>Ollama · vLLM · FakeLLM"]
    MCP["<b>MCP</b><br/>FastMCP server over stdio<br/>6 read-only tools"]
    KG[("<b>Knowledge graph</b><br/>RDF · SPARQL · SHACL · PROV-O<br/>rdflib or Apache Jena Fuseki")]
    A2A["<b>Remote Research agent</b><br/>Google A2A protocol<br/>Agent Card + JSON-RPC"]
    OUT["<b>Written only after approval</b><br/>outbox/*.eml · minutes · audit log"]
    SRC["<b>External sources</b><br/>arXiv · DBLP · GitLab REST<br/>calendar · theses · course"]

    UI <-->|"HTTP + live SSE"| API
    API -->|"astream · Command(resume)"| G
    CLI --> G
    G <--> CP
    G -->|"structured output"| LLM
    G -->|"tool calls"| MCP
    G <-->|"SPARQL · validated writes"| KG
    G -.->|"optional: message/send"| A2A
    G -->|"execute node"| OUT
    MCP -->|"REST"| SRC

    classDef ui fill:#FFFFFF,stroke:#1C1C1C,color:#1C1C1C
    classDef core fill:#EF5E4B,stroke:#C9442F,color:#FFFFFF
    classDef store fill:#FBF7F4,stroke:#1C1C1C,color:#1C1C1C
    classDef dep fill:#FDECE9,stroke:#EF5E4B,color:#1C1C1C
    classDef ext fill:#F2F2F2,stroke:#9A9A9A,color:#1C1C1C
    class UI,CLI,API ui
    class G core
    class CP,KG store
    class LLM,MCP,A2A,OUT dep
    class SRC ext
```

### The agent graph (what LangGraph executes)

```mermaid
flowchart TD
    S([START]) --> CO["<b>Coordinator</b><br/>goal + calendar → Plan<br/>sends one A2A task per agent"]

    CO -- "Send" --> RE["<b>Research</b><br/>arXiv + DBLP<br/>LLM ranks relevance"]
    CO -- "Send" --> PR["<b>Project</b><br/>open GitLab issues"]
    CO -- "Send" --> TE["<b>Teaching</b><br/>course deadlines"]
    CO -- "Send" --> ST["<b>Student</b><br/>thesis milestones"]

    RE --> KGN[("Knowledge graph<br/>findings + PROV-O")]
    PR --> KGN
    TE --> KGN
    ST --> KGN

    KGN -- "SPARQL" --> ME["<b>Meeting</b><br/>agenda + action items"]
    KGN -- "SPARQL" --> CM["<b>Communication</b><br/>reminder e-mails"]

    ME --> EC{"<b>Evidence Checker</b><br/>does every item cite<br/>a sourced finding?"}
    CM --> EC

    EC -- "unsourced items<br/>(first pass only)" --> SR["<b>source_round</b><br/>source_request → drafting agent<br/>source_response ← drafting agent"]
    SR --> EC
    EC -- "verified draft<br/>unsourced items removed" --> AP[/"<b>approval</b><br/>interrupt() · run paused<br/>approve · edit · reject"/]
    AP -- "Command(resume=decisions)" --> EX["<b>execute</b><br/>.eml to outbox · minutes<br/>audit log · open action items"]
    EX --> E([END])

    classDef parallel fill:#FDECE9,stroke:#EF5E4B,color:#1C1C1C
    classDef human fill:#1C1C1C,stroke:#1C1C1C,color:#fff
    class RE,PR,TE,ST parallel
    class AP human
```

The four collectors run in the **same superstep**, which a test asserts. Meeting and
Communication run after them, and the Evidence Checker waits for both (a join). The
`approval` node has no side effects, because LangGraph re-runs an interrupted node from the
start on resume. All writing happens in `execute`.

### One run, end to end

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant API as FastAPI
    participant G as LangGraph
    participant C as Coordinator
    participant W as Collectors (x4, parallel)
    participant M as MCP server
    participant K as Knowledge graph
    participant D as Meeting + Communication
    participant E as Evidence Checker
    participant L as LLM

    U->>API: POST /runs with the goal
    API-->>U: run_id, then a live SSE stream
    API->>G: astream(state, thread_id = run_id)
    G->>C: coordinator
    C->>M: calendar_events (next 7 days)
    C->>L: goal + group context, returns a Plan (JSON schema)
    C->>K: A2A task messages as prov:Activity
    par Send fan-out, one superstep
        G->>W: research, project, teaching, student
        W->>M: arxiv_search, dblp_search, gitlab_list_issues, course_deadlines, thesis_milestones
        M-->>W: items with source_url and retrieved_at
        W->>L: rate paper relevance (Research only)
        W->>K: SHACL-validated findings with PROV-O
    end
    G->>D: meeting + communication
    D->>K: SPARQL: this run's findings, open action items, people
    D->>L: draft agenda and e-mails citing finding ids
    G->>E: evidence_checker
    E->>K: does each cited finding have prov:wasDerivedFrom?
    E-->>D: source_request for an unsourced item
    D-->>E: source_response (no finding found)
    E->>L: does the sentence match its source? (real LLM only)
    E->>K: mark kept findings Verified, remove the rest with a reason
    G-->>API: interrupt(draft), state saved in SQLite
    API-->>U: awaiting_approval + draft
    U->>API: POST /runs/:id/decision (approve, edit, reject)
    API->>G: Command(resume = decisions)
    G->>G: execute: .eml files, minutes, audit log
    API-->>U: list of files written
```

### Provenance of a single fact

```mermaid
flowchart LR
    F["<b>kyudo:Finding</b><br/>#19 Exam preparation notes<br/>kyudo:confidence 1.0<br/>kyudo:verification Verified"]
    SRC["Source<br/>gitlab.example/.../issues/19"]
    AG["<b>prov:SoftwareAgent</b><br/>Project agent"]
    T["2026-12-07T09:14:00Z"]
    ACT["<b>prov:Activity</b><br/>the delegated sub-task"]
    TASK["<b>kyudo:AgentMessage</b><br/>Coordinator → Project · task"]
    RES["<b>kyudo:AgentMessage</b><br/>Project → Coordinator · result"]

    F -->|"prov:wasDerivedFrom"| SRC
    F -->|"prov:wasAttributedTo"| AG
    F -->|"prov:generatedAtTime"| T
    F -->|"prov:wasGeneratedBy"| ACT
    ACT -->|"prov:wasAssociatedWith"| AG
    ACT -->|"prov:wasInformedBy"| TASK
    RES -->|"kyudo:concerns"| F
```

This chain is what the UI's **"Why?"** panel shows:

<p align="center">
  <img src="docs/images/why-provenance.png" alt="The Why? panel showing source, agent, time, confidence and message chain" width="900">
</p>

And the human-in-the-loop step. The Evidence Checker has already struck through an item no
agent could source:

<p align="center">
  <img src="docs/images/approval.png" alt="Approve, edit or reject each item; the unsourced item is removed with a reason" width="900">
</p>

---

## Tech stack

| Layer | Technology |
|---|---|
| Orchestration | LangGraph 1.2 (`StateGraph`, `Send`, `interrupt`, SQLite checkpointer), LangChain |
| LLM | Any OpenAI-compatible endpoint via `langchain-openai`; Ollama `qwen2.5:7b-instruct` locally |
| Tools | Model Context Protocol: FastMCP server (stdio) + `langchain-mcp-adapters` client |
| Agent interop | Google A2A protocol (`a2a-sdk` 1.4, spec 1.0): Agent Card + JSON-RPC |
| Knowledge graph | RDF (rdflib), SPARQL, SHACL (pyshacl), W3C PROV-O; optional Apache Jena Fuseki |
| API / UI | FastAPI, Server-Sent Events, a single dependency-free HTML page |
| Data sources | arXiv API, DBLP API, GitLab REST API, iCalendar |
| Tooling | uv, pytest, ruff, Docker Compose |

## Quick start

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                      # offline defaults: fake LLM + fixture data
uv run uvicorn kyudo.api:app              # open http://127.0.0.1:8000 and press Run
```

| Want to… | Do this |
|---|---|
| Run the tests (offline, about 20 s) | `uv run pytest` |
| Use the terminal instead of the browser | `uv run python scripts/demo.py --offline` |
| Use a real model | in `.env`: `USE_FAKE_LLM=false`, and set `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` |
| Use live arXiv / DBLP / GitLab | `DATA_MODE=live` (+ `GITLAB_TOKEN` with `read_api` scope) |
| Run Research as a remote A2A agent | `uv run python -m kyudo.a2a_research`, then `RESEARCH_A2A_URL=http://127.0.0.1:9001` |
| Store the graph in Fuseki | set `FUSEKI_ADMIN_PASSWORD` in `.env`, `docker compose up -d fuseki`, then `KG_STORE=fuseki` |

## What is proven by tests

| Capability | Proof |
|---|---|
| Orchestrator–worker graph, 4 collectors in one superstep | `test_four_collectors_run_in_the_same_superstep` · [tests/test_graph.py](tests/test_graph.py) |
| Coordinator plans and delegates with typed agent messages | `test_one_task_and_one_result_message_per_subtask` · [tests/test_graph.py](tests/test_graph.py) |
| Evidence Checker sends unsourced items back once, then removes them | `test_unsourced_item_gets_one_source_request_then_is_removed_with_a_reason` · [tests/test_hitl.py](tests/test_hitl.py) |
| Facts read back only via SPARQL | `test_meeting_agenda_cites_findings_read_back_from_the_graph` · [tests/test_graph.py](tests/test_graph.py) |
| No source, no fact (SHACL) + full provenance | [tests/test_kg.py](tests/test_kg.py) |
| Model-agnostic: only env vars change | `test_changing_only_env_vars_changes_the_llm_endpoint` · [tests/test_config_and_llm.py](tests/test_config_and_llm.py) |
| GitLab, arXiv, DBLP through MCP | [tests/test_mcp.py](tests/test_mcp.py) · [tests/test_connectors.py](tests/test_connectors.py) |
| Pause, approve/edit/reject, resume after restart | [tests/test_hitl.py](tests/test_hitl.py) · [tests/test_api.py](tests/test_api.py) |
| Prompt injection never becomes an e-mail | `test_injected_issue_text_never_becomes_an_email` · [tests/test_hitl.py](tests/test_hitl.py) |
| Remote agent over Google A2A | [tests/test_a2a_remote.py](tests/test_a2a_remote.py) (real HTTP server) |
| Same graph on Apache Jena Fuseki | [tests/test_fuseki.py](tests/test_fuseki.py) (live part needs Docker) |

## Measured on a real open-weight model

Apple M4, 16 GB, Ollama 0.34.1, `qwen2.5:7b-instruct`, fixture data, one run up to the
approval pause. All numbers come from `var/run_metrics.jsonl`; tokens are as reported by Ollama.

| Run | Change | LLM calls (failed) | Tokens in / out | Wall time |
|---|---|---|---|---|
| 1 | baseline: `function_calling` structured output | 14 (10) | 7,802 / 1,295 | 260 s |
| 2 | `json_schema` structured output + Coordinator prompt fix | 11 (0) | 5,528 / 1,265 | 203 s |
| 3 | agenda structure in the Meeting prompt | 18 (0) | 7,349 / 2,165 | 346 s |
| 4 | concrete agenda items, one e-mail per person | 14 (1, retried OK) | 6,380 / 1,620 | 428 s |

**What the real model taught me:** with tool-calling output the 7B model echoed its own input
back as the tool arguments. Switching to JSON-schema constrained decoding took failures from
10 to 0. The model also skipped agents when the prompt said "only if it helps", and copied
section headings literally. The Evidence Checker's LLM step caught that last one by
flagging those items. Details in [LEARNING.md](LEARNING.md#8-running-on-a-real-open-weight-model-phase-7-ollama-qwen257b-instruct).

## Design decisions

- **The knowledge graph is the agents' shared memory.** Drafting agents query facts with
  SPARQL instead of receiving another agent's output as prompt text. This keeps every
  sentence traceable to a finding id.
- **Validate before insert.** A SHACL shape requires `prov:wasDerivedFrom`,
  `prov:wasAttributedTo`, `prov:generatedAtTime` and a confidence in [0, 1].
- **Side effects only after approval.** `interrupt()` re-runs its node on resume, so the
  approval node is pure and `execute` is the only writer.
- **Untrusted input stays data.** Tool output is wrapped in a `<data>` block that cannot be
  closed from inside. E-mail recipients come from a person-id allowlist. The UI renders text
  with `textContent` only.
- **Remote agents are untrusted too.** Findings from the A2A agent are re-validated and
  stored locally with provenance; the remote side never writes the graph.

## Project structure

```
kyudo/
├── graph.py              LangGraph state, nodes and edges
├── runtime.py · runner.py  KG + checkpointer + MCP toolbox; stream → UI events
├── agents/               coordinator, research, project, teaching, student,
│                         meeting, communication, evidence_checker
├── execute.py            the only writer: .eml, minutes, audit log
├── kg/                   rdflib store, SHACL shapes, named SPARQL queries, Fuseki store
├── mcp_server/           FastMCP server + arXiv / DBLP / GitLab / calendar connectors
├── a2a_research.py       Research agent over Google's A2A protocol
├── api.py · static/      FastAPI + SSE, single-page UI
└── llm.py · prompts.py   model factory, structured output with one retry, data wrapping
data/fixtures/            fictional lab: people, theses, course, issues, papers, calendar
tests/                    75 offline tests + opt-in live tests
LEARNING.md               per-component notes with interview Q&As
```

## Limitations

- Live DBLP currently answers automated requests with an anti-bot page; the connector
  reports this clearly instead of working around it. Live arXiv works.
- "Sending" e-mail means writing `.eml` files to `outbox/`; nothing leaves the machine.
- A 7B model still makes content mistakes. The Evidence Checker flags doubtful items but
  cannot judge relevance.
- The Evidence Checker makes one LLM call per draft item, which dominates latency on a laptop.
- Single user, no authentication. The Fuseki update endpoint is bound to localhost only.
