"""What the screens show: a pick (a sprite and its agent) and its labels."""

from dataclasses import dataclass
from datetime import datetime

from rich.text import Text
from textual.widgets import OptionList
from textual.widgets.option_list import Option

from wisp.core import Agent, Box, Line

LINE_STYLE = {"prompt": ("› ", "bold cyan"), "steer": ("» ", "bold yellow"),
              "error": ("› ", "bold red")}
TEXT_STYLE = {"info": "dim", "tool": "dim cyan", "error": "red"}
RESULT_LIMIT = 100
SCROLLBAR = 2
STATE_STYLE = {"running": "green", "warm": "yellow", "cold": "dim"}


@dataclass(frozen=True)
class Pick:
    """A sprite and its agent (None when it has none yet)."""

    box: Box
    agent: Agent | None = None

    @property
    def key(self) -> tuple[str, str | None]:
        return (self.box.id, self.agent and self.agent.id)


def box_label(box: Box) -> Text:
    style = STATE_STYLE.get(box.state, "dim")
    return Text.assemble(("■ ", style), box.name, (f"  {box.state}", style))


def agent_label(agent: Agent) -> Text:
    dot = ("● ", "cyan") if agent.running else ("○ ", "dim")
    preview = agent.preview or "(no prompt yet)"
    return Text.assemble(dot, (agent.harness or "agent", "bold"), "  ", (preview, "dim"))


def search_text(pick: Pick) -> str:
    if pick.agent:
        harness = pick.agent.harness or "agent"
        return f"agent {harness}: {pick.agent.preview} · {pick.box.name}"
    return f"sprite {pick.box.name} · {pick.box.state}"


def render_line(line: Line) -> Text:
    if line.kind in LINE_STYLE:
        return Text.assemble(LINE_STYLE[line.kind], (line.text, TEXT_STYLE.get(line.kind, "")))
    return Text(line.text, style=TEXT_STYLE.get(line.kind, ""))


def status(pick: Pick, now: datetime) -> Text:
    """What one agent is doing, most urgent first."""
    box, agent = pick.box, pick.agent
    if not agent:
        return Text(f"■ {box.state}, no agent", "dim")
    if agent.running:
        return Text("● working", "cyan")
    when = "" if box.live else f", {box.state}"  # warm or cold
    if agent.asks:
        return Text(f"? asks{when}", "yellow")
    return Text(f"○ waiting{when}", "dim")


def one_line(text: Text, width: int) -> Text:
    """A row never wraps: it ends in … where the panel ends (OptionList would wrap it)."""
    text = text.copy()
    text.plain = text.plain.splitlines()[0] if text.plain else ""
    text.truncate(max(width, 10), overflow="ellipsis")
    return text


def result_rows(pick: Pick) -> list[tuple[Text, str]]:
    """Every reply the agent wrote, newest first: (row, the whole reply)."""
    results = sorted(pick.agent.results if pick.agent else (),
                     key=lambda r: r.at.timestamp() if r.at else 0, reverse=True)
    return [(Text.assemble((f"{r.at:%H:%M}  " if r.at else "", "dim"), r.text.strip()), r.text)
            for r in results[:RESULT_LIMIT]]


def fill(panel: OptionList, rows: list[Text], empty: str, keep: int | None = None) -> None:
    """Replace a list's rows, one line each, and keep a highlighted row if it still exists."""
    width = (panel.content_region.width or 200) - SCROLLBAR  # leave room for a scrollbar
    panel.clear_options()
    options = [Option(one_line(text, width)) for text in rows]
    panel.add_options(options or [Option(Text(empty, "dim"), disabled=True)])
    if keep is not None and keep < len(rows):
        panel.highlighted = keep
