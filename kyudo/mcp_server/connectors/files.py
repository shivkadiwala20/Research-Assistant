"""Thesis milestones and course deadlines from YAML files (the group keeps them in git)."""

from __future__ import annotations

from pathlib import Path

import yaml

from kyudo.mcp_server.connectors import envelope, fixture_url


def thesis_milestones(data_dir: Path) -> dict:
    path = data_dir / "theses.yaml"
    doc = yaml.safe_load(path.read_text())
    items = [
        {
            "thesis_id": t["id"],
            "thesis_title": t["title"],
            "student": t["student"],
            "supervisor": t["supervisor"],
            "title": m["title"],
            "due": str(m["due"]),
            "source_url": f"{doc['source_url']}#{t['id']}",
        }
        for t in doc["theses"]
        for m in t["milestones"]
    ]
    return envelope(fixture_url(path), "fixtures", sorted(items, key=lambda i: i["due"]))


def course_deadlines(data_dir: Path) -> dict:
    path = data_dir / "course.yaml"
    doc = yaml.safe_load(path.read_text())
    course = doc["course"]
    items = [
        {
            "course_id": course["id"],
            "course_name": course["name"],
            "title": d["title"],
            "due": str(d["due"]),
            "responsible": d["responsible"],
            "source_url": f"{doc['source_url']}#{course['id']}",
        }
        for d in doc["deadlines"]
    ]
    return envelope(fixture_url(path), "fixtures", sorted(items, key=lambda i: i["due"]))
