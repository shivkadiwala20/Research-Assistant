# Kyudo core

A multi-agent assistant that prepares a university research group's weekly meeting.
A Coordinator plans the work, four collector agents gather facts in parallel (papers,
GitLab issues, teaching deadlines, thesis milestones), every fact goes into an RDF
knowledge graph with provenance, an Evidence Checker removes anything without a source,
and nothing (e-mails, minutes) is written until a human approves.

All data in this repo is fictional (`data/fixtures/`, `*.example` domains).

```
Browser / CLI ──► FastAPI (SSE) ──► LangGraph StateGraph  (SQLite checkpoints, thread_id = run_id)
                                     coordinator ──Send──► research | project | teaching | student   (parallel)
                                          │                    │ MCP client ──► Kyudo MCP server ──► arXiv · DBLP · GitLab · fixtures
                                          │                    ▼
                                          │           knowledge graph (rdflib or Fuseki, PROV-O, SHACL)
                                          ▼                    │ SPARQL
                                     meeting + communication ◄─┘
                                          ▼
                                     evidence_checker ⇄ source_round   (one send-back round)
                                          ▼
                                     approval  (interrupt: approve / edit / reject)
                                          ▼
                                     execute   (.eml to outbox/, minutes, audit log)
```

## Run it

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                                  # offline defaults: fake LLM + fixtures
uv run pytest                                         # offline, no network, no model
uv run python scripts/demo.py --offline               # terminal demo, asks approve/edit/reject
uv run uvicorn kyudo.api:app                          # browser UI at http://127.0.0.1:8000
```

- **Real LLM:** in `.env` set `USE_FAKE_LLM=false` and point `LLM_BASE_URL` / `LLM_API_KEY`
  / `LLM_MODEL` at any OpenAI-compatible server (e.g. Ollama with `qwen2.5:7b-instruct`).
- **Live data:** `DATA_MODE=live` uses the real arXiv / DBLP / GitLab REST APIs
  (GitLab needs `GITLAB_TOKEN` with `read_api` scope and a project you can read).
- **Remote agent over A2A:** `uv run python -m kyudo.a2a_research`, then
  `RESEARCH_A2A_URL=http://127.0.0.1:9001`.
- **Fuseki store:** set `FUSEKI_ADMIN_PASSWORD` in `.env`, `docker compose up -d fuseki`,
  then `KG_STORE=fuseki`. Live tests: `KYUDO_FUSEKI_URL=http://127.0.0.1:3030/ds uv run pytest tests/test_fuseki.py`.

## Capabilities and the tests that prove them

| | Capability | Proof |
|---|---|---|
| C1 | LangGraph orchestrator–worker with `Send` fan-out | [`kyudo/graph.py`](kyudo/graph.py), `test_four_collectors_run_in_the_same_superstep` ([tests/test_graph.py](tests/test_graph.py)) |
| C2 | Coordinator plans; 7 specialised agents, collectors in parallel | `test_one_task_and_one_result_message_per_subtask` ([tests/test_graph.py](tests/test_graph.py)) |
| C3 | Agent-to-agent messages incl. send-back; Google A2A protocol for one agent | `test_unsourced_item_gets_one_source_request_then_is_removed_with_a_reason` ([tests/test_hitl.py](tests/test_hitl.py)), [tests/test_a2a_remote.py](tests/test_a2a_remote.py) |
| C4 | Shared RDF knowledge graph, read back only via SPARQL | `test_meeting_agenda_cites_findings_read_back_from_the_graph` ([tests/test_graph.py](tests/test_graph.py)), [tests/test_kg.py](tests/test_kg.py), [tests/test_fuseki.py](tests/test_fuseki.py) |
| C5 | Provenance (source, agent, time, confidence) enforced by SHACL | `test_a_finding_without_a_source_is_refused_by_shacl`, `test_provenance_returns_…` ([tests/test_kg.py](tests/test_kg.py)) |
| C6 | Model-agnostic via one OpenAI-compatible endpoint | `test_changing_only_env_vars_changes_the_llm_endpoint` ([tests/test_config_and_llm.py](tests/test_config_and_llm.py)) |
| C7 | GitLab, arXiv, DBLP via MCP + REST | [tests/test_mcp.py](tests/test_mcp.py), [tests/test_connectors.py](tests/test_connectors.py) |
| C8 | Human-in-the-loop: `interrupt()`, approve / edit / reject, resume after restart | [tests/test_hitl.py](tests/test_hitl.py), [tests/test_api.py](tests/test_api.py) |
| C9 | Evidence Checker: "no source, no statement" | `test_findings_behind_kept_items_are_marked_verified` ([tests/test_hitl.py](tests/test_hitl.py)) |

## Measured on a real model

Apple M4, 16 GB, Ollama 0.34.1, `qwen2.5:7b-instruct`, fixture data, one run up to the
approval pause (from `var/run_metrics.jsonl`; tokens as reported by Ollama):

| Run | Change | LLM calls (failed) | Tokens in / out | Wall time |
|---|---|---|---|---|
| 1 | baseline, `function_calling` structured output | 14 (10) | 7,802 / 1,295 | 260 s |
| 2 | `json_schema` structured output, Coordinator prompt fix | 11 (0) | 5,528 / 1,265 | 203 s |
| 3 | agenda structure in Meeting prompt | 18 (0) | 7,349 / 2,165 | 346 s |
| 4 | concrete agenda items, one e-mail per person | 14 (1, retried OK) | 6,380 / 1,620 | 428 s |

Most calls are the Evidence Checker's per-item source check. What changed and why:
[LEARNING.md §8](LEARNING.md).

## Limitations

- Live DBLP currently answers automated requests with an anti-bot page; the connector
  reports this as an actionable error instead of working around it. Live arXiv works.
- "Sending" e-mail means writing `.eml` files to `outbox/`; nothing is sent.
- A 7B model still makes content mistakes (e.g. files issues under action items in run 4);
  the Evidence Checker flags doubtful items but cannot judge relevance.
- The Evidence Checker makes one LLM call per draft item, which dominates latency.
- The Fuseki SPARQL Update endpoint has no authentication; compose binds it to 127.0.0.1.
- Single user, no authentication on the API; meant for local demos.

## Notes

AI-assisted code: this project was written with Claude Code (Anthropic) under my direction;
every phase was tested and reviewed before commit. Design notes and interview Q&As per
component: [LEARNING.md](LEARNING.md).

Skills used to build it: `tdd`, `mcp-builder` (LangGraph skills were retired stubs, so
the installed package source was used instead).
