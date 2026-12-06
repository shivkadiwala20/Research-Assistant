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
`.with_structured_output(Model, include_raw=True, method="function_calling")` →
on a validation error, one retry with the error text → otherwise `value=None` and the
failed attempt is logged in `calls`.

**Interview questions.**
1. *How is the system model-agnostic?* Every OpenAI-compatible server (Ollama, vLLM,
   a university gateway) speaks the same `/v1/chat/completions` API, so switching models
   means changing `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`. The test
   `test_changing_only_env_vars_changes_the_llm_endpoint` proves no code changes.
2. *Why `method="function_calling"` instead of JSON schema mode?* Tool/function calling
   is the most widely supported structured-output mechanism across OpenAI-compatible
   servers; strict `json_schema` response formats are not implemented everywhere.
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
