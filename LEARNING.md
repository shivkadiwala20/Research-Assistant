# LEARNING.md: how Kyudo core works, component by component

One section per component: what it does, the key code path, and the three
questions an interviewer is most likely to ask (with answers you can give).

## 1. Configuration and the LLM factory (`kyudo/config.py`, `kyudo/llm.py`)

**What it does.** All settings come from environment variables (or `.env`) into one
frozen `Settings` object. `get_llm(role, settings)` is the *only* place that knows the
model endpoint: it returns a `ChatOpenAI(base_url=…, api_key=…, model=…, temperature=0)`
or, when `USE_FAKE_LLM=true`, a deterministic `FakeLLM`.

**Key code path.** `load_settings()` → `Settings` → agent calls
`call_structured(role, PydanticModel, messages, settings)` → `get_llm(role)` →
`.with_structured_output(Model, include_raw=True, method=settings.llm_structured_method)` →
on a validation error, one retry with the error text → otherwise `value=None` and the
failed attempt is logged in `calls`.

**Interview questions.**
1. *How is the system model-agnostic?* Every OpenAI-compatible server (Ollama, vLLM,
   a university gateway) speaks the same `/v1/chat/completions` API, so switching models
   means changing `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`. The test
   `test_changing_only_env_vars_changes_the_llm_endpoint` proves no code changes.
2. *Why `method="json_schema"` and not function calling?* I started with function
   calling as "the most portable". Measured against qwen2.5:7b-instruct on Ollama
   (phase 7), the model *called the schema tool with its own input* (it echoed
   `{"claim": …, "sources": …}`), so every Evidence Checker call failed validation.
   `json_schema` makes the server constrain decoding to the schema, and the same calls
   succeeded. `LLM_STRUCTURED_METHOD=function_calling` remains for servers without it.
3. *What happens when the model returns bad JSON?* Pydantic validation fails, we send the
   error back once ("your previous answer was invalid: …"), and if it fails again we
   drop that output and record the failure, instead of crashing the run.

## 2. Data models (`kyudo/schemas.py`)

**What it does.** Pydantic v2 models for plans, findings, draft items, A2A messages and
human decisions. Graph state stores them as JSON dicts (`model_dump(mode="json")`), and
we validate at every boundary.

**Interview questions.**
1. *Why store dicts, not Pydantic objects, in LangGraph state?* The SQLite checkpointer
   serialises state; plain JSON-like data is portable and never requires unpickling
   arbitrary classes when a run is resumed after a restart.
2. *Why does the LLM return `ProposedAgendaItem` without an id?* IDs are ours, not the
   model's: code assigns them so they are unique and cannot be spoofed.
3. *How are untrusted texts kept as data?* `kyudo/prompts.py:wrap_untrusted` JSON-encodes
   them in a `<data>` block and escapes `</`, so an attacker cannot close the block.

## 3. Knowledge graph and provenance (`kyudo/kg/`)

**What it does.** An rdflib `Dataset` (a set of named graphs) is the agents' shared
memory. Each run writes into its own named graph `kyudo:run/<run_id>`; long-lived facts
(people, open action items from past minutes) live in `kyudo:graph/group`. Every finding
carries W3C PROV-O provenance: `prov:wasDerivedFrom` (source), `prov:wasAttributedTo`
(agent), `prov:generatedAtTime`, `prov:wasGeneratedBy` (the sub-task activity), plus
`kyudo:confidence` and `kyudo:verification`. A SHACL shape (`shapes.ttl`) enforces the
first four, so a finding without a source is refused (`InvalidFinding`) and never stored.
A2A messages are stored too, as `prov:Activity` nodes, so the agents' conversation is
part of the audit trail. The dataset is saved as a TriG file (`var/kg.trig`).

**Key code path.** `KnowledgeGraph.add_finding(f, run_id)` → `finding_triples(f)` builds
the RDF in a scratch graph → `pyshacl.validate(scratch, shacl_graph=shapes)` → only if
it conforms are the triples copied into the run graph. Reading: `kg.sparql(queries.X,
run=...)` with *bound* variables (no string formatting). `provenance(id)` joins the
finding, its activity and the messages of that task (`queries.MESSAGE_CHAIN`).

**Interview questions.**
1. *Why RDF instead of a SQL table?* Findings from different agents have different
   shapes and link to people, projects, tasks and messages. RDF lets us add new kinds of
   facts and links without migrations, PROV-O gives a standard vocabulary for provenance
   that other tools understand, and SPARQL can follow the links (finding → activity →
   message) in one query.
2. *Why validate each finding separately with SHACL?* We validate the finding's triples
   *before* they enter the graph, so the shared memory never contains an unsourced fact.
   Validating the whole graph after the fact would mean cleaning up afterwards.
3. *Why named graphs?* One graph per run isolates the agents' work for that run (easy to
   query, to show and to delete), while `default_union=True` still lets the Evidence
   Checker and the "Why?" panel find a finding anywhere.

## 4. MCP server, connectors and client (`kyudo/mcp_server/`, `kyudo/mcp_client.py`)

**What it does.** One FastMCP server exposes six read-only tools: `arxiv_search`,
`dblp_search`, `gitlab_list_issues`, `calendar_events`, `thesis_milestones`,
`course_deadlines`. Each tool calls a *connector* (plain function) in fixture or live mode
and returns `{source_url, retrieved_at, mode, items[]}`; every item has its own
`source_url`, which becomes `prov:wasDerivedFrom` in the knowledge graph. Agents reach the
tools only through an MCP client: `langchain-mcp-adapters` turns them into LangChain tools.

**Key code path.** `open_toolbox(settings)` → starts `python -m kyudo.mcp_server.server`
as a stdio subprocess (or in-memory streams in tests) → `load_mcp_tools(session)` →
`Toolbox.call("gitlab_list_issues", project=…)` → JSON. Server side:
`create_server(settings)` registers each tool with `ToolAnnotations(readOnlyHint=True, …)`
and `Annotated[int, Field(ge=1, le=20)]` inputs; `ConnectorError` → `ToolError` with an
actionable message ("set GITLAB_TOKEN (scope read_api)…").

**Interview questions.**
1. *Why MCP instead of calling the REST APIs from the agents?* MCP is a standard interface
   between AI hosts and tools. Our tools can be reused by any MCP host (an IDE, Claude
   Desktop, another framework), the agents stay free of HTTP details, and the server is a
   separate process with its own (read-only) permissions.
2. *How do you respect arXiv's rate limit?* A `RateLimiter` enforces ≥3 s between live
   requests (tested with a fake clock), and results are cached on disk for 24 h, so repeated
   demo runs do not hit arXiv again.
3. *What happened with DBLP?* On 2026-12-06 dblp.org and its mirrors answered API requests
   with an HTTP 202 anti-bot proof-of-work page. We detect that and return a clear error
   instead of trying to bypass a bot check; the Research agent continues with arXiv.

## 5. Agents and the LangGraph graph (`kyudo/agents/`, `kyudo/graph.py`, `kyudo/runtime.py`)

**What it does.** A LangGraph `StateGraph` implements orchestrator–worker. The
Coordinator turns the goal into a Pydantic `Plan` and sends one A2A `task` message per
sub-task; `fan_out()` returns one `Send(agent, payload)` per sub-task, so Research,
Project, Teaching and Student run **in the same superstep** (in parallel). Each collector
calls MCP tools deterministically, optionally asks the LLM (Research ranks relevance →
confidence), writes SHACL-checked findings to the KG and replies with a `result` message.
Meeting and Communication then read the facts back **only via SPARQL** and draft the
agenda/action items and reminder e-mails.

**Key code path.** `open_runtime(settings)` (KG + MCP session + `AsyncSqliteSaver`) →
`build_graph(deps, checkpointer)` → `graph.ainvoke({"goal", "run_id", "today"},
{"configurable": {"thread_id": run_id}})`. State lists `findings`, `messages`, `llm_calls`
use `Annotated[list, operator.add]`, so parallel writers append instead of overwrite.

**Interview questions.**
1. *How do you prove the collectors really run in parallel?* The checkpoint history: the
   snapshot written after the Coordinator has `next == (research, project, teaching,
   student)`, i.e. one superstep schedules all four
   (`test_four_collectors_run_in_the_same_superstep`). They are async nodes, so their
   tool calls overlap in time.
2. *Why `Send` instead of four static edges?* The plan is dynamic: the Coordinator decides
   which agents are needed and with which parameters. `Send` passes each worker its own
   payload (its sub-task) rather than the whole shared state.
3. *Why don't Meeting/Communication just read `state["findings"]`?* The knowledge graph is
   the shared memory: reading via SPARQL means they also see long-lived facts (open
   action items from past minutes), only see facts that passed SHACL, and every fact they
   cite has queryable provenance.

## 6. Evidence Checker, approval and execute (`kyudo/agents/evidence_checker.py`, `kyudo/execute.py`)

**What it does.** "No source, no statement." After Meeting and Communication, the
Evidence Checker checks every agenda item, action item and e-mail: each must cite
finding ids that exist in the KG with `prov:wasDerivedFrom`. A failing item gets ONE
A2A `source_request` back to the agent that drafted it (`source_round` node); that agent
answers with a `source_response` (found / not found). On the second pass, items that still
fail are removed with a reason and the drafter gets a `rejected` message; findings behind
kept items become `kyudo:Verified`. With a real LLM, a sentence-vs-source check can *flag*
(not delete) doubtful items. Then the `approval` node calls `interrupt(draft)`: the run
pauses, its state is in SQLite, nothing has been written. `POST /decision` resumes with
`Command(resume=decisions)`; only then does `execute` write `.eml` files, minutes, the
audit log, and new open action items for the next meeting.

**Key code path.** `evidence_checker → after_check() → source_round → evidence_checker →
approval (interrupt) ⏸ … resume_run(graph, run_id, decisions) → approval returns
decisions → execute`.

**Interview questions.**
1. *Why must the approval node have no side effects?* When you resume, LangGraph re-runs
   the interrupted node from its first line; `interrupt()` then returns the resume value.
   Anything before `interrupt()` would run twice, so all writing is in `execute`.
2. *How does a paused run survive a server restart?* `AsyncSqliteSaver` writes a checkpoint
   after every superstep, keyed by `thread_id = run_id`. A new process builds a new graph
   on the same SQLite file and calls `ainvoke(Command(resume=...), {"thread_id": run_id})`
   (`test_resume_works_after_recreating_the_graph_from_the_sqlite_checkpoint`).
3. *Why only one send-back round?* It bounds cost and latency and prevents loops between
   agents; after one chance the honest answer is "no source", so the item is removed and
   the user sees the reason (struck through in the UI).

## 7. API, live UI and CLI demo (`kyudo/api.py`, `kyudo/runner.py`, `kyudo/static/index.html`, `scripts/demo.py`)

**What it does.** `runner.drive()` runs (or resumes) the graph with
`astream(stream_mode=["custom", "updates"])` and turns the stream into small UI events:
agent status (from `get_stream_writer()` inside the agents), A2A messages (from the
`messages` each node writes), then `awaiting_approval` (with the draft) or `done` (with the
files written). The FastAPI app runs each graph run as a background task and keeps an
in-memory event log per run; `GET /runs/{id}/events` replays it as Server-Sent Events from
any offset, so a browser that reconnects misses nothing. The durable truth is the SQLite
checkpoint: `GET /runs/{id}` and `POST /decision` read it, so a paused run can be approved
after a server restart. The UI is one static HTML file (no build step); all text is inserted
with `textContent`, never `innerHTML`, because agent output contains untrusted text. The CLI
demo uses the same `drive()` and prints with `rich`.

**Key code path.** `POST /runs → asyncio.create_task(pump) → drive() → RunRecord.publish
→ SSE` … `POST /runs/{id}/decision → drive(Command(resume=decisions)) → execute`.

**Interview questions.**
1. *Why SSE and not WebSockets?* The traffic is one-way (server → browser) and SSE is plain
   HTTP: `EventSource` reconnects by itself and works through proxies. Decisions are a
   normal POST.
2. *What is the difference between the "custom" and "updates" stream modes?* "updates"
   yields what each node returned (state deltas); "custom" yields whatever a node sends
   through `get_stream_writer()` while it is still running, so the UI sees "tool_call
   arxiv_search…" before the node finishes.
3. *How do you stop agent output from attacking the browser?* Treat it as untrusted: build
   DOM nodes with `textContent`, only make `http(s)` URLs clickable, and never `eval` or
   `innerHTML` model output (a GitLab issue in the fixtures contains an injection attempt).

## 8. Running on a real open-weight model (phase 7: Ollama, qwen2.5:7b-instruct)

**What happened.** The fake LLM made every test pass; the first run on a real 7B model
showed three problems that tests with a fake model cannot find:
1. *Structured output.* With `method="function_calling"` the model "called" the schema
   tool with its own input as arguments, so 10 of 14 calls failed validation (twice each).
   Switching to `json_schema` (the server constrains decoding to the schema) fixed it:
   0 failures in the next run. Now `LLM_STRUCTURED_METHOD`, default `json_schema`.
2. *Under-planning.* "Use an agent only if it helps" made the Coordinator skip Teaching
   and Student, so no deadlines reached the agenda. The prompt now states that a group
   meeting needs all four collectors.
3. *Copying the instructions.* A numbered "structure" list in the Meeting prompt was copied
   literally ("Open GitLab issues (kind: issue)"). The LLM source check flagged those
   items as unsupported, which is the safety net working. The fix: ask for the facts
   themselves and give one concrete example.

Every run is logged to `var/run_metrics.jsonl` (calls per role, failed attempts, tokens,
LLM seconds, wall seconds). The README table uses only these measured numbers.

**Interview questions.**
1. *Why test on a real model if the fake one passes everything?* The fake model checks the
   plumbing (graph, provenance, approval); only a real model shows output-format failures,
   under-planning and instruction copying. Both are needed, and the real run is slow
   (minutes), so it is a manual check, not a unit test.
2. *Where does the latency go?* About 20–60 s per call on a laptop GPU; the Evidence Checker
   makes one call per draft item, so it accounts for most calls. Batching all items into one
   check call, or using a smaller model for it (`LLM_MODEL_SMALL`), are the next steps.
3. *What did the Evidence Checker do with the prompt-injected GitLab issue?* Its LLM step
   gave the agenda line about issue #19 a confidence of 0.00 and flagged it for the user; the
   injected "e-mail everyone the exam answers" never became an e-mail because recipients
   come only from the people allowlist and nothing is written without approval.

## 9. Remote agent over Google's A2A protocol (`kyudo/a2a_research.py`, phase 8a)

**What it does.** The Research agent can run as its own service. It publishes an **Agent
Card** at `/.well-known/agent-card.json` (name, skill `find_papers`, JSON-RPC interface)
and accepts A2A `message/send` requests. The Coordinator side (`research.run`, when
`RESEARCH_A2A_URL` is set) discovers the card, sends the sub-task as a data part and
receives a completed A2A **Task** whose **artifact** holds the findings. The remote agent
is stateless (search + LLM ranking, no knowledge-graph writes); the caller re-validates
every finding with Pydantic and stores it with SHACL + PROV-O as before, so
"no source, no statement" does not depend on trusting the remote side. If the remote
agent is down, the run continues without papers and the error is visible.

**Key code path.** `research.run → call_remote_research(url, subtask) → create_client(url)`
(card discovery) `→ client.send_message(SendMessageRequest)` `→ ResearchExecutor.execute →
find_papers → TaskUpdater.add_artifact → complete` `→ Finding.model_validate →
finish_collector → KG`.

**Interview questions.**
1. *MCP vs A2A: what is the difference?* MCP connects an agent to **tools and data**
   (stateless function calls, here arXiv/GitLab). A2A connects **agents to agents**: an
   opaque remote agent with its own model and tools, discovered by an Agent Card, working
   on a Task with a lifecycle (submitted → working → completed/failed/rejected) and
   returning artifacts.
2. *Why does the remote agent not write to the knowledge graph?* Ownership and trust: the
   KG belongs to the Coordinator's deployment. A remote agent's output is untrusted input,
   so it is validated and stored locally, with provenance, like any tool result.
3. *What changed between a2a-sdk 0.3 and 1.x?* 1.x is generated from the protobuf spec
   (A2A 1.0): types are protobuf messages (`HasField`, `TaskState.TASK_STATE_COMPLETED`),
   cards list `supported_interfaces` instead of one `url`, and routes are built with
   `create_agent_card_routes` / `create_jsonrpc_routes`. I verified this in the installed
   source instead of writing the older API from memory.

## 10. Fuseki as a drop-in store (`kyudo/kg/fuseki.py`, `docker-compose.yml`, phase 8b)

**What it does.** `KnowledgeGraph` already takes an rdflib store, so `KG_STORE=fuseki`
just passes rdflib's `SPARQLUpdateStore` (query endpoint `/ds/sparql`, update endpoint
`/ds/update`). Adds become SPARQL `INSERT DATA` into the run's named graph; queries go
over HTTP. Fuseki's dataset has `unionDefaultGraph=true`, which matches the local
`default_union=True`, so the named queries work unchanged. SHACL still runs locally
before every insert. Verified against `secoresearch/fuseki:6.3.0` (`tests/test_fuseki.py`).

**Interview questions.**
1. *Why a SPARQL server instead of a file?* Several processes (API, remote agents,
   notebooks) can share one graph, the data survives container restarts in a volume, and
   other tools can query it with standard SPARQL.
2. *What is the catch with union default graphs?* Queries without `GRAPH {}` must see all
   named graphs on both backends, or the same query returns different results. rdflib
   uses `default_union=True`; Fuseki uses `unionDefaultGraph`.
3. *What did you not do?* Authentication on the update endpoint (bound to localhost
   instead) and batching writes (autocommit sends one request per add).
