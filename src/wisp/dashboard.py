"""Home's agent list: two lines per agent, with a status that says who needs you.

Each agent has exactly one sprite, so a row is both. Enter moves into the agent's
results. The rules are plain functions, so they are easy to test.
"""

from datetime import UTC, datetime

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widgets import OptionList
from textual.widgets.option_list import Option

from wisp.view import Pick

RESULT_LIMIT = 100
SCROLLBAR = 2


def agents_title(fleet: list[Pick]) -> str:
    """`Agents · 2 working · n starts one`."""
    working = sum(1 for p in fleet if p.agent and p.agent.running)
    return f"Agents · {working} working · n starts one"


def status(pick: Pick, now: datetime) -> Text:
    """What one agent is doing, most urgent first."""
    box, agent = pick.box, pick.agent
    if not agent:
        return Text("■ no agent", "dim")
    setup = box.labels.get("wisp/setup")
    if setup == "running":
        return Text("◌ setting up", "cyan")
    if setup == "failed":
        return Text("✗ setup failed", "bold red")
    if agent.running:
        return Text("● working", "cyan")
    when = "" if box.live else f", {box.state}"  # warm or cold: reading it starts it
    if agent.asks:  # its last reply is a question: your turn
        return Text.assemble(("? needs you", "bold yellow"), (when, "dim"))
    return Text.assemble(("✓ done", "bold green"), (when, "dim"))


def agent_row(pick: Pick, now: datetime) -> Text:
    """Two lines: `● working  claude`, then `Fix the flaky test  tacoda/wisp`."""
    agent, labels = pick.agent, pick.box.labels
    harness = (agent.harness if agent else None) or "-"
    task = (agent.preview if agent else "") or labels.get("wisp/task") or pick.box.name
    repo = labels.get("wisp/repo", "")
    return Text.assemble(status(pick, now), "  ", (harness, "bold"), "\n", task,
                         (f"  {repo}" if repo else "", "dim"))


def fit(text: Text, width: int, lines: int = 1) -> Text:
    """A row never wraps: it keeps its first lines, each ending in … at the panel's edge."""
    kept = text.split("\n")[:lines] or [Text("")]
    for line in kept:
        line.truncate(max(width, 10), overflow="ellipsis")
    return Text("\n").join(kept)


def result_rows(pick: Pick) -> list[tuple[Text, str]]:
    """Every reply the agent wrote, newest first: (row, the whole reply)."""
    results = sorted(pick.agent.results if pick.agent else (),
                     key=lambda r: r.at.timestamp() if r.at else 0, reverse=True)
    return [(Text.assemble((f"{r.at:%H:%M}  " if r.at else "", "dim"), r.text.strip()), r.text)
            for r in results[:RESULT_LIMIT]]


def fill(panel: OptionList, rows: list[Text], empty: str, keep: int | None = None) -> None:
    """Replace a list's rows, each as many lines as the list's `row_lines` (1 by default),
    and keep a highlighted row if it still exists."""
    width = (panel.content_region.width or 200) - SCROLLBAR  # leave room for a scrollbar
    lines = getattr(panel, "row_lines", 1)
    panel.clear_options()
    options = [Option(fit(text, width, lines)) for text in rows]
    panel.add_options(options or [Option(Text(empty, "dim"), disabled=True)])
    if keep is not None and keep < len(rows):
        panel.highlighted = keep


class Dashboard(Vertical):
    class Highlighted(Message):
        """The cursor is on an agent in the agent list."""

        def __init__(self, box_id: str | None):
            super().__init__()
            self.box_id = box_id

    class Opened(Message):
        """Enter on an agent: open its view."""

        def __init__(self, pick: Pick):
            super().__init__()
            self.pick = pick

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.fleet: list[Pick] = []

    def compose(self) -> ComposeResult:
        yield OptionList(id="agents")

    def on_mount(self) -> None:
        self.query_one("#agents").border_title = agents_title([])
        self.query_one("#agents").row_lines = 2

    def show(self, fleet: list[Pick], now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        panel = self.query_one("#agents", OptionList)
        keep = self.key_at(panel.highlighted)  # from the old fleet, so the cursor stays put
        self.fleet = fleet
        self.query_one("#agents", OptionList).border_title = agents_title(fleet)
        ids = [p.box.id for p in fleet]
        rows = [agent_row(p, now) for p in fleet]
        fill(panel, rows, "No agents. Press n to start one.",
             ids.index(keep) if keep in ids else 0)

    def key_at(self, index: int | None) -> str | None:
        return self.fleet[index].box.id if index is not None and index < len(self.fleet) else None

    def copy_text(self) -> str:
        return self.key_at(self.query_one("#agents", OptionList).highlighted) or ""

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        """Only your own cursor moves the details: a refresh refilling a list must not."""
        if event.option_list.has_focus:
            self.follow(event.option_list)

    def on_descendant_focus(self, event) -> None:
        """Moving into a list shows the agent under its cursor."""
        self.follow(event.widget)

    def follow(self, widget) -> None:
        """Tell the app which agent is under this list's cursor, if it is one of ours."""
        if box_id := self.box_under(widget.id):
            self.post_message(self.Highlighted(box_id))

    def box_under(self, list_id: str | None) -> str | None:
        if list_id == "agents":
            return self.highlighted_box()
        return None

    def highlighted_box(self) -> str | None:
        return self.key_at(self.query_one("#agents", OptionList).highlighted)

    def select(self, box_id: str) -> None:
        """Put the agent list's cursor on this agent."""
        ids = [p.box.id for p in self.fleet]
        if box_id in ids:
            self.query_one("#agents", OptionList).highlighted = ids.index(box_id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if event.option_index < len(self.fleet):
            self.post_message(self.Opened(self.fleet[event.option_index]))
