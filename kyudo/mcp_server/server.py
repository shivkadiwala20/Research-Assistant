"""The Kyudo MCP server (FastMCP, stdio transport by default).

Six read-only tools. Agents never call REST APIs directly; they call these tools
through an MCP client, so the same tools could be used by any MCP host
(Claude Desktop, an IDE, another agent framework).

Run it on its own:  uv run python -m kyudo.mcp_server.server
"""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from kyudo.config import Settings, load_settings
from kyudo.mcp_server.connectors import ConnectorError, arxiv, calendar, dblp, files, gitlab

# Agents only get read-only tools (design rule). The hints tell MCP hosts the same.
READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
)
LOCAL_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)

Query = Annotated[
    str,
    Field(min_length=2, max_length=200, description="Search words, e.g. 'multi-agent provenance'"),
]
MaxResults = Annotated[int, Field(ge=1, le=20, description="How many results (1-20)")]
IsoDate = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="Date as YYYY-MM-DD")]


def create_server(settings: Settings) -> FastMCP:
    mcp = FastMCP("kyudo", log_level="WARNING")  # keep request logs off stderr
    live = settings.data_mode == "live"

    def guarded(fn, *args, **kwargs) -> dict:
        """Turn connector failures into MCP tool errors with an actionable message."""
        try:
            return fn(*args, **kwargs)
        except ConnectorError as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool(annotations=READ_ONLY)
    def arxiv_search(query: Query, max_results: MaxResults = 5) -> dict:
        """Search arXiv for papers. Returns title, authors, date, short summary and link.

        Live mode is rate-limited to one request every 3 s and cached for 24 h.
        """
        if live:
            return guarded(arxiv.search_live, query, max_results, cache_dir=settings.cache_dir)
        return arxiv.search_fixture(settings.fixtures_dir, query, max_results)

    @mcp.tool(annotations=READ_ONLY)
    def dblp_search(query: Query, max_results: MaxResults = 5) -> dict:
        """Search DBLP for computer-science publications (title, authors, venue, year, link)."""
        if live:
            return guarded(dblp.search_live, query, max_results)
        return dblp.search_fixture(settings.fixtures_dir, query, max_results)

    @mcp.tool(annotations=READ_ONLY)
    def gitlab_list_issues(
        project: Annotated[
            str,
            Field(
                min_length=3,
                max_length=200,
                description="GitLab project path, e.g. 'group/project'",
            ),
        ],
        state: Annotated[
            str, Field(pattern="^(opened|closed|all)$", description="opened, closed or all")
        ] = "opened",
        labels: Annotated[
            str, Field(max_length=200, description="Comma-separated labels that must all be set")
        ] = "",
    ) -> dict:
        """List GitLab issues of a project (number, title, labels, assignee, short text, link)."""
        if live:
            return guarded(
                gitlab.list_issues_live,
                settings.gitlab_url,
                settings.gitlab_token,
                project,
                state,
                labels,
            )
        return gitlab.list_issues_fixture(settings.fixtures_dir, project, state, labels)

    @mcp.tool(annotations=READ_ONLY)
    def calendar_events(start: IsoDate, end: IsoDate) -> dict:
        """List calendar events whose start date is between start and end (inclusive)."""
        if start > end:
            raise ToolError("start must be on or before end (YYYY-MM-DD)")
        if live:
            return guarded(calendar.events_live, settings.calendar_ics_url, start, end)
        return calendar.events_fixture(settings.fixtures_dir, start, end)

    @mcp.tool(annotations=LOCAL_READ_ONLY)
    def thesis_milestones() -> dict:
        """List all thesis milestones (thesis, student, supervisor, title, due date)."""
        return files.thesis_milestones(settings.fixtures_dir)

    @mcp.tool(annotations=LOCAL_READ_ONLY)
    def course_deadlines() -> dict:
        """List the course's deadlines (title, due date, responsible person)."""
        return files.course_deadlines(settings.fixtures_dir)

    return mcp


def main() -> None:
    # The parent process passes DATA_MODE etc. in the environment (Settings.mcp_env).
    create_server(load_settings()).run(transport="stdio")


if __name__ == "__main__":
    main()
