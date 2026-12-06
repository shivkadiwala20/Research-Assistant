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
