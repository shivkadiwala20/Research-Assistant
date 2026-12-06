"""GitLab issues via the REST API v4 (gitlab.com or a university instance).

Live mode needs a personal access token with the `read_api` scope for private
projects. We use plain httpx instead of python-gitlab: one GET request does not
justify another dependency.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import quote

import httpx

from kyudo.mcp_server.connectors import ConnectorError, envelope, fixture_url

DESCRIPTION_LIMIT = 1000  # focused output: agents need the gist, not whole threads


def _focus(issue: dict, assignee: str | None) -> dict:
    return {
        "iid": issue["iid"],
        "title": issue["title"],
        "state": issue["state"],
        "labels": issue.get("labels", []),
        "assignee": assignee,
        "updated_at": issue.get("updated_at"),
        "description": (issue.get("description") or "")[:DESCRIPTION_LIMIT],
        "source_url": issue["web_url"],
    }


def _wanted(issue: dict, state: str, labels: str) -> bool:
    wanted_labels = {x.strip() for x in labels.split(",") if x.strip()}
    state_ok = state == "all" or issue["state"] == state
    return state_ok and wanted_labels <= set(issue.get("labels", []))


def list_issues_fixture(fixtures_dir: Path, project: str, state: str, labels: str) -> dict:
    path = fixtures_dir / "gitlab_issues.json"
    issues = json.loads(path.read_text())
    items = [_focus(i, i.get("assignee")) for i in issues if _wanted(i, state, labels)]
    items.sort(key=lambda i: i["iid"])
    return envelope(fixture_url(path), "fixtures", items)


def list_issues_live(
    base_url: str,
    token: str | None,
    project: str,
    state: str,
    labels: str,
    client: httpx.Client | None = None,
) -> dict:
    # The project path "group/project" must be URL-encoded into one path segment.
    url = f"{base_url.rstrip('/')}/api/v4/projects/{quote(project, safe='')}/issues"
    params = {"state": state, "per_page": 20, "order_by": "updated_at"}
    if labels:
        params["labels"] = labels
    headers = {"PRIVATE-TOKEN": token} if token else {}
    own_client = client is None
    client = client or httpx.Client(timeout=20)
    try:
        response = client.get(url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise ConnectorError(
            f"could not reach GitLab at {base_url} ({exc}); check GITLAB_URL and the network"
        ) from exc
    finally:
        if own_client:
            client.close()
    if response.status_code in (401, 403):
        raise ConnectorError(
            f"GitLab returned {response.status_code} for project {project!r}: set GITLAB_TOKEN "
            "(personal access token, scope read_api) in .env, or use a public project"
        )
    if response.status_code == 404:
        raise ConnectorError(
            f"GitLab project {project!r} not found: check GITLAB_PROJECT (namespace/project)"
        )
    if response.status_code != 200:
        raise ConnectorError(f"GitLab returned HTTP {response.status_code}; retry later")
    items = [_focus(i, (i.get("assignee") or {}).get("name")) for i in response.json()]
    return envelope(str(response.url), "live", items)
