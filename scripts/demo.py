"""CLI demo: the same flow as the browser UI, in the terminal.

uv run python scripts/demo.py --offline              # fake LLM + fixtures, interactive
uv run python scripts/demo.py --offline --approve-all
uv run python scripts/demo.py                        # uses .env (e.g. Ollama)
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run without installing

from langgraph.types import Command  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.panel import Panel  # noqa: E402
from rich.prompt import Prompt  # noqa: E402
from rich.table import Table  # noqa: E402

from kyudo.config import load_settings  # noqa: E402
from kyudo.runner import drive  # noqa: E402
from kyudo.runtime import new_run_config, open_runtime  # noqa: E402
from kyudo.schemas import DISPLAY_NAMES  # noqa: E402

console = Console()
COLOURS = {
    "task": "cyan",
    "result": "green",
    "source_request": "red",
    "source_response": "yellow",
    "rejected": "red",
}


def name(agent: str) -> str:
    return DISPLAY_NAMES.get(agent, agent)


def show(event: dict) -> None:
    t = event["type"]
    if t == "plan":
        table = Table(title="Plan (Coordinator)", show_lines=False)
        table.add_column("agent"), table.add_column("instruction"), table.add_column("params")
        for st in event["plan"]["subtasks"]:
            table.add_row(name(st["agent"]), st["instruction"], str(st["params"]))
        console.print(table)
    elif t == "agent":
        detail = event.get("detail") or ""
        if event["status"] == "findings":
            detail = f"{event['count']} finding(s): " + "; ".join(event.get("labels", []))
        console.print(
            f"  [bold]{name(event['agent'])}[/bold] [dim]{event['status']}[/dim] {detail}"
        )
    elif t == "message":
        c = event.get("content", {})
        summary = c.get("instruction") or c.get("summary") or c.get("reason") or c.get("note") or ""
        colour = COLOURS.get(event["performative"], "white")
        console.print(
            f"    ✉ {name(event['sender'])} → {name(event['recipient'])} "
            f"[{colour}]{event['performative']}[/{colour}] [dim]{summary[:90]}[/dim]"
        )
    elif t == "error":
        console.print(f"[red]error:[/red] {event.get('detail')}")


def show_draft(draft: dict) -> list[tuple[str, dict]]:
    items: list[tuple[str, dict]] = []
    for title, key in (
        ("Agenda", "agenda"),
        ("Action items", "action_items"),
        ("E-mails (written to outbox/ only after approval)", "emails"),
    ):
        console.print(f"\n[bold]{title}[/bold]")
        for item in draft[key]:
            items.append((key, item))
            if key == "emails":
                body = f"To: {', '.join(item['to'])}\nSubject: {item['subject']}\n\n{item['body']}"
                console.print(Panel(body, title=item["id"], expand=False))
            else:
                console.print(
                    f"  • {item['text']}  [dim]({item['id']}, "
                    f"{len(item['finding_ids'])} source(s))[/dim]"
                )
            if item.get("flag"):
                console.print(f"    [yellow]⚠ {item['flag']}[/yellow]")
    if draft["removed_items"]:
        console.print("\n[bold]Removed by the Evidence Checker[/bold]")
        for r in draft["removed_items"]:
            console.print(f"  [strike]{r['text']}[/strike]  [red]{r['reason']}[/red]")
    return items


def ask_decisions(items: list[tuple[str, dict]], approve_all: bool) -> list[dict]:
    decisions = []
    for key, item in items:
        if approve_all:
            decisions.append({"item_id": item["id"], "action": "approve"})
            continue
        label = item.get("text") or item.get("subject")
        choice = Prompt.ask(
            f"{label[:70]!r}: [a]pprove / [e]dit / [r]eject", choices=["a", "e", "r"], default="a"
        )
        if choice == "e":
            field = "body" if key == "emails" else "text"
            new = Prompt.ask(f"new {field}", default=item[field])
            decisions.append({"item_id": item["id"], "action": "edit", "edited_text": new})
        else:
            decisions.append(
                {"item_id": item["id"], "action": "approve" if choice == "a" else "reject"}
            )
    return decisions


async def main() -> None:
    parser = argparse.ArgumentParser(description="Kyudo core demo (terminal)")
    parser.add_argument("--goal", default="Prepare Thursday's group meeting")
    parser.add_argument(
        "--offline",
        action="store_true",
        help="fake LLM + fixture data (no network, no model needed)",
    )
    parser.add_argument("--approve-all", action="store_true", help="approve every item")
    args = parser.parse_args()

    settings = load_settings()
    if args.offline:
        settings = dataclasses.replace(settings, use_fake_llm=True, data_mode="fixtures")
    llm = "FakeLLM" if settings.use_fake_llm else f"{settings.llm_model} @ {settings.llm_base_url}"
    console.print(
        Panel(
            f"Goal: {args.goal}\nLLM: {llm}\nData: {settings.data_mode} (today = {settings.today})",
            title="Kyudo core demo",
        )
    )

    async with open_runtime(settings) as rt:
        run_id, _, state = new_run_config(args.goal, settings)
        paused = None
        async for event in drive(rt.graph, state, run_id, settings):
            show(event)
            if event["type"] == "awaiting_approval":
                paused = event
        if paused is None:
            return
        m = paused["metrics"]
        console.print(
            f"\n[dim]{m['llm_calls']} LLM call(s), tokens in/out: "
            f"{m['input_tokens']}/{m['output_tokens']}, {m['wall_seconds']} s[/dim]"
        )
        console.print(
            Panel(
                "The run is paused (LangGraph interrupt). Nothing has been written yet.",
                style="bold",
            )
        )
        decisions = ask_decisions(show_draft(paused["draft"]), args.approve_all)
        async for event in drive(rt.graph, Command(resume=decisions), run_id, settings):
            show(event)
            if event["type"] == "done":
                ex = event["executed"]
                console.print(
                    Panel(
                        "\n".join(ex["emails"] + ([ex["minutes"]] if ex["minutes"] else []))
                        or "nothing approved",
                        title="Written after approval",
                    )
                )


if __name__ == "__main__":
    asyncio.run(main())
