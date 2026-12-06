"""All configuration comes from environment variables (optionally a .env file).

Why one Settings object: every other module receives it as an argument instead of
reading os.environ itself. That keeps tests simple (build a Settings, pass it in)
and makes it obvious which knobs exist.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# The fixture scenario is written around the week of Monday 2026-12-07
# (group meeting on Thursday 2026-12-10). In fixture mode "today" defaults to that
# Monday so "deadlines in the next 7 days" always finds the same items.
FIXTURE_TODAY = date(2026, 12, 7)


@dataclass(frozen=True)
class Settings:
    # LLM endpoint (C6: the only place the model is configured)
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_model_small: str | None
    llm_structured_method: Literal["json_schema", "function_calling"]
    use_fake_llm: bool
    # Data sources
    data_mode: Literal["fixtures", "live"]
    today: date
    fixtures_dir: Path
    gitlab_url: str
    gitlab_token: str | None
    gitlab_project: str
    calendar_ics_url: str | None
    cache_dir: Path
    mcp_transport: Literal["stdio", "memory"]
    # Outputs
    outbox_dir: Path
    minutes_dir: Path
    audit_log: Path
    kg_path: Path
    checkpoint_db: Path
    user: str
    # Evidence Checker: below this LLM confidence an item is flagged for the user
    evidence_threshold: float
    # Phase 8a: if set, the Research agent is called remotely over the A2A protocol
    research_a2a_url: str | None = None
    # Phase 8b: knowledge-graph backend (file = rdflib + TriG file, fuseki = SPARQL server)
    kg_store: Literal["file", "fuseki"] = "file"
    fuseki_url: str = "http://127.0.0.1:3030/ds"

    def mcp_env(self) -> dict[str, str]:
        """Environment for the MCP server subprocess (stdio transport).

        The server is a separate process, so it needs its own copy of the data
        settings. Secrets are passed only if set.
        """
        env = {
            "DATA_MODE": self.data_mode,
            "KYUDO_TODAY": self.today.isoformat(),
            "KYUDO_FIXTURES_DIR": str(self.fixtures_dir),
            "KYUDO_CACHE_DIR": str(self.cache_dir),
            "GITLAB_URL": self.gitlab_url,
            "GITLAB_PROJECT": self.gitlab_project,
            "PATH": os.environ.get("PATH", ""),
        }
        if self.gitlab_token:
            env["GITLAB_TOKEN"] = self.gitlab_token
        if self.calendar_ics_url:
            env["CALENDAR_ICS_URL"] = self.calendar_ics_url
        return env


def read_env_file(path: Path | None) -> dict[str, str]:
    """Parse a simple KEY=value .env file (no export, no multi-line values).

    We parse it ourselves instead of adding python-dotenv: ten lines of code is
    cheaper than one more dependency (constraint 1: small stack).
    """
    if path is None or not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(
    env: Mapping[str, str] | None = None,
    env_file: Path | None = PROJECT_ROOT / ".env",
) -> Settings:
    """Build Settings from (in order of priority) env, then the .env file, then defaults.

    `env=None` means "use the real process environment".
    """
    merged = read_env_file(env_file)
    merged.update(os.environ if env is None else env)

    def get(key: str, default: str = "") -> str:
        return merged.get(key) or default

    def path(key: str, default: Path) -> Path:
        return Path(merged[key]) if merged.get(key) else default

    data_mode = get("DATA_MODE", "fixtures")
    if data_mode not in ("fixtures", "live"):
        raise ValueError(f"DATA_MODE must be 'fixtures' or 'live', got {data_mode!r}")

    today_raw = get("KYUDO_TODAY")
    if today_raw:
        today = date.fromisoformat(today_raw)
    else:
        today = FIXTURE_TODAY if data_mode == "fixtures" else date.today()

    transport = get("KYUDO_MCP_TRANSPORT", "stdio")
    if transport not in ("stdio", "memory"):
        raise ValueError(f"KYUDO_MCP_TRANSPORT must be 'stdio' or 'memory', got {transport!r}")

    method = get("LLM_STRUCTURED_METHOD", "json_schema")
    if method not in ("json_schema", "function_calling"):
        raise ValueError(
            f"LLM_STRUCTURED_METHOD must be 'json_schema' or 'function_calling', got {method!r}"
        )

    kg_store = get("KG_STORE", "file")
    if kg_store not in ("file", "fuseki"):
        raise ValueError(f"KG_STORE must be 'file' or 'fuseki', got {kg_store!r}")

    var = PROJECT_ROOT / "var"
    return Settings(
        llm_base_url=get("LLM_BASE_URL", "http://localhost:11434/v1"),
        llm_api_key=get("LLM_API_KEY", "ollama"),
        llm_model=get("LLM_MODEL", "qwen2.5:7b-instruct"),
        llm_model_small=get("LLM_MODEL_SMALL") or None,
        llm_structured_method=method,  # type: ignore[arg-type]
        use_fake_llm=_bool(merged.get("USE_FAKE_LLM"), default=False),
        data_mode=data_mode,  # type: ignore[arg-type]
        today=today,
        fixtures_dir=path("KYUDO_FIXTURES_DIR", PROJECT_ROOT / "data" / "fixtures"),
        gitlab_url=get("GITLAB_URL", "https://gitlab.com").rstrip("/"),
        gitlab_token=get("GITLAB_TOKEN") or None,
        gitlab_project=get("GITLAB_PROJECT", "demo-lab/kyudo-demo"),
        calendar_ics_url=get("CALENDAR_ICS_URL") or None,
        cache_dir=path("KYUDO_CACHE_DIR", PROJECT_ROOT / ".cache"),
        mcp_transport=transport,  # type: ignore[arg-type]
        outbox_dir=path("KYUDO_OUTBOX_DIR", PROJECT_ROOT / "outbox"),
        minutes_dir=path("KYUDO_MINUTES_DIR", PROJECT_ROOT / "data" / "minutes"),
        audit_log=path("KYUDO_AUDIT_LOG", PROJECT_ROOT / "audit_log.jsonl"),
        kg_path=path("KYUDO_KG_PATH", var / "kg.trig"),
        checkpoint_db=path("KYUDO_CHECKPOINT_DB", var / "checkpoints.sqlite"),
        user=get("KYUDO_USER", "demo-user"),
        evidence_threshold=float(get("KYUDO_EVIDENCE_THRESHOLD", "0.5")),
        research_a2a_url=get("RESEARCH_A2A_URL") or None,
        kg_store=kg_store,  # type: ignore[arg-type]
        fuseki_url=get("FUSEKI_URL", "http://127.0.0.1:3030/ds"),
    )
