"""Calendar events from an iCal (.ics) file or URL."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from pathlib import Path

import httpx
from icalendar import Calendar

from kyudo.mcp_server.connectors import ConnectorError, envelope, fixture_url

# Where the fixture calendar "lives" (a fictional URL on a reserved .example domain).
FIXTURE_CALENDAR_URL = "https://calendar.example/demo-lab/calendar.ics"


def _as_utc(value: date | datetime) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.combine(value, time(0, 0), tzinfo=UTC)  # all-day event


def _events(ics: bytes, start: str, end: str, calendar_url: str) -> list[dict]:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    items = []
    for ev in Calendar.from_ical(ics).walk("VEVENT"):
        begins = _as_utc(ev.decoded("DTSTART"))
        if not (first <= begins.date() <= last):
            continue
        ends = ev.get("DTEND")
        items.append(
            {
                "uid": str(ev.get("UID")),
                "summary": str(ev.get("SUMMARY", "")),
                "start": begins.isoformat(),
                "end": _as_utc(ev.decoded("DTEND")).isoformat() if ends else None,
                "description": str(ev.get("DESCRIPTION", ""))[:500],
                "source_url": f"{calendar_url}#{ev.get('UID')}",
            }
        )
    return sorted(items, key=lambda e: e["start"])


def events_fixture(fixtures_dir: Path, start: str, end: str) -> dict:
    path = fixtures_dir / "calendar.ics"
    items = _events(path.read_bytes(), start, end, FIXTURE_CALENDAR_URL)
    return envelope(fixture_url(path), "fixtures", items)


def events_live(ics_url: str | None, start: str, end: str) -> dict:
    if not ics_url:
        raise ConnectorError("no calendar configured: set CALENDAR_ICS_URL in .env")
    try:
        response = httpx.get(ics_url, timeout=20, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise ConnectorError(
            f"could not fetch the calendar ({exc}); check CALENDAR_ICS_URL"
        ) from exc
    if response.status_code != 200:
        raise ConnectorError(f"calendar URL returned HTTP {response.status_code}")
    return envelope(ics_url, "live", _events(response.content, start, end, ics_url))
