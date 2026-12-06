"""Shared pytest setup.

Every test runs offline: fake LLM, fixture data, and all output paths inside a
temporary folder so tests never touch the real outbox/ or knowledge graph.
"""

from pathlib import Path

import pytest

from kyudo.config import Settings, load_settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def offline_env(tmp_path: Path) -> dict[str, str]:
    """Environment for a fully offline run with every output under tmp_path."""
    return {
        "USE_FAKE_LLM": "true",
        "DATA_MODE": "fixtures",
        "KYUDO_TODAY": "2026-12-07",
        "LLM_BASE_URL": "http://localhost:11434/v1",
        "LLM_API_KEY": "ollama",
        "LLM_MODEL": "qwen2.5:7b-instruct",
        "KYUDO_OUTBOX_DIR": str(tmp_path / "outbox"),
        "KYUDO_MINUTES_DIR": str(tmp_path / "minutes"),
        "KYUDO_AUDIT_LOG": str(tmp_path / "audit_log.jsonl"),
        "KYUDO_KG_PATH": str(tmp_path / "kg.trig"),
        "KYUDO_CHECKPOINT_DB": str(tmp_path / "checkpoints.sqlite"),
        "KYUDO_CACHE_DIR": str(tmp_path / "cache"),
        "KYUDO_MCP_TRANSPORT": "memory",
    }


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Offline settings; ignores any real .env file on the developer's laptop."""
    return load_settings(env=offline_env(tmp_path), env_file=None)
