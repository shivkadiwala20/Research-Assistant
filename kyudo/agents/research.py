"""Research agent: recent papers on the group's topics (arXiv + DBLP via MCP).

Search is deterministic tool calls; the LLM only ranks relevance, and that score
becomes the finding's confidence.
"""

from __future__ import annotations

import yaml

from kyudo.agents.common import Deps, call_tool, emit, finish_collector
from kyudo.llm import call_structured
from kyudo.prompts import DATA_RULES, wrap_untrusted
from kyudo.schemas import RESEARCH, Finding, PaperRanking, new_id, utcnow

SYSTEM = f"""You are the Research agent of a university research group.
Rate how relevant each paper is to the group's topics, from 0.0 (unrelated) to 1.0
(directly on topic). Return one score per paper id.
{DATA_RULES}"""

MIN_RELEVANCE = 0.4  # below this a paper is not worth the group's meeting time
MAX_PAPERS = 5


async def run(payload: dict, deps: Deps) -> dict:
    """Graph node: find papers (here, or via the remote A2A agent) and store them."""
    emit("agent", agent=RESEARCH, status="started")
    subtask, url = payload["subtask"], deps.settings.research_a2a_url
    if url:
        from kyudo.a2a_research import call_remote_research  # optional dependency

        emit("agent", agent=RESEARCH, status="tool_call", detail=f"A2A message/send -> {url}")
        findings, errors, calls = await call_remote_research(url, subtask)
        return finish_collector(
            RESEARCH, payload, deps, findings, errors, calls, via=f"remote A2A agent {url}"
        )
    findings, errors, calls = await find_papers(subtask, deps)
    return finish_collector(RESEARCH, payload, deps, findings, errors, calls)


async def find_papers(subtask: dict, deps: Deps) -> tuple[list[Finding], list[str], list[dict]]:
    """Search + rank. No knowledge-graph writes, so the remote A2A agent can reuse it."""
    params = subtask.get("params", {})
    topics = params.get("topics") or _default_topics(deps)
    max_results = int(params.get("max_results", 3))
    errors: list[str] = []

    papers: dict[str, dict] = {}  # source_url -> paper (dedupe across sources)
    for topic in topics:
        for tool in ("arxiv_search", "dblp_search"):
            res = await call_tool(
                RESEARCH, deps, tool, errors, query=topic, max_results=max_results
            )
            for item in res["items"]:
                papers.setdefault(item["source_url"], {**item, "via": tool})
    candidates = list(papers.values())
    for i, p in enumerate(candidates, start=1):
        p["id"] = f"p{i}"  # short ids are easy for a small model to copy back

    scores: dict[str, float] = {}
    calls: list[dict] = []
    if candidates:
        data = {
            "topics": topics,
            "papers": [
                {"id": p["id"], "title": p["title"], "summary": p.get("summary", "")[:300]}
                for p in candidates
            ],
        }
        ranked = await call_structured(
            RESEARCH,
            PaperRanking,
            [("system", SYSTEM), ("human", wrap_untrusted("input", data))],
            deps.settings,
        )
        calls = ranked.calls
        if ranked.value:
            scores = {s.paper_id: s.relevance for s in ranked.value.papers}
        else:
            errors.append("relevance ranking failed; papers kept with confidence 0.5")

    kept = sorted(candidates, key=lambda p: -scores.get(p["id"], 0.5))
    findings = [
        Finding(
            id=new_id("f"),
            kind="paper",
            label=p["title"],
            source_url=p["source_url"],
            agent=RESEARCH,
            retrieved_at=utcnow(),
            confidence=round(scores.get(p["id"], 0.5), 2),
            source_text=f"{p['title']}. {p.get('summary', '')}"[:1000],
            task_id=subtask["id"],
        )
        for p in kept
        if scores.get(p["id"], 0.5) >= MIN_RELEVANCE
    ][:MAX_PAPERS]
    return findings, errors, calls


def _default_topics(deps: Deps) -> list[str]:
    group = yaml.safe_load((deps.settings.fixtures_dir / "group.yaml").read_text())
    return [p["topic"] for p in group["projects"]]
