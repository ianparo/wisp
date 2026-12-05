"""Home: every agent at a glance. Three numbers, then one line per agent.

Each agent has exactly one sprite, so a line is both. Home only shows; Enter
opens an agent's view, where the work happens. The rules are plain functions,
so they are easy to test.
"""

from datetime import UTC, datetime

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from wisp.inbox import Item
from wisp.view import Pick

RESULT_LIMIT = 100
CARDS = 3  # agents working, in inbox, sprites awake
INBOX_LOOKS = {"asks": ("?", "yellow"), "waiting": ("○", "cyan"), "error": ("▲", "red"),
               "degraded": ("▲", "yellow")}
SCROLLBAR = 2


def metrics(fleet: list[Pick], inbox: int = 0) -> list[tuple[str, str]]:
    working = sum(1 for p in fleet if p.agent and p.agent.running)
    return [
        ("agents working", str(working)),
        ("in inbox", str(inbox)),
        ("sprites awake", str(sum(1 for p in fleet if p.box.live))),
    ]


def status(pick: Pick, now: datetime) -> Text:
    """What one agent is doing, most urgent first."""
    box, agent = pick.box, pick.agent
    if box.issue:
        return Text(f"▲ {box.issue}", "red")
    if not agent:
        return Text(f"■ {box.state}, no agent", "dim")
    if agent.running:
        return Text("● working", "cyan")
    when = "" if box.live else ", asleep"
    if agent.asks:
        return Text(f"? asks{when}", "yellow")
    return Text(f"○ waiting{when}", "dim")


def inbox_row(item: Item, names: dict[str, str]) -> Text:
    """`12:00  ? asks  agent-fix  Ship it?`"""
    mark, color = INBOX_LOOKS.get(item.kind, ("·", "dim"))
    who = names.get(item.box_id, item.box_id) if item.box_id else ""
    return Text.assemble((f"{item.at:%H:%M}  " if item.at else "", "dim"),
                         (f"{mark} {item.kind}", color), (f"  {who}" if who else "", "bold"),
                         f"  {item.text}")


def agent_row(pick: Pick, now: datetime) -> Text:
    """`● working  claude  Fix the flaky test  tacoda/wisp`"""
    agent, labels = pick.agent, pick.box.labels
    harness = (agent.harness if agent else None) or "-"
    task = (agent.preview if agent else "") or labels.get("wisp/task") or pick.box.name
    repo = labels.get("wisp/repo", "")
    return Text.assemble(status(pick, now), "  ", (harness, "bold"), "  ", task,
                         (f"  {repo}" if repo else "", "dim"))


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


class InboxList(OptionList):
    """The inbox on Home. Its keys act on the highlighted item."""

    BINDINGS = [Binding("y", "act('approve')", "Approve"), Binding("d", "act('deny')", "Deny"),
                Binding("p", "act('feedback')", "Feedback"),
                Binding("x", "act('dismiss')", "Dismiss")]

    def action_act(self, action: str) -> None:
        self.post_message(Dashboard.Acted(action))


class Dashboard(Vertical):
    class Acted(Message):
        """A key on the inbox: approve, deny, feedback, dismiss, or open."""

        def __init__(self, action: str):
            super().__init__()
            self.action = action

    class Opened(Message):
        """Enter on an agent: open its view."""

        def __init__(self, pick: Pick):
            super().__init__()
            self.pick = pick

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.fleet: list[Pick] = []
        self.items: list[Item] = []
        self.inbox_count = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="metrics"):
            for index in range(CARDS):
                yield Static(classes="metric", id=f"metric-{index}")
        yield InboxList(id="inbox")
        yield OptionList(id="agents")

    def on_mount(self) -> None:
        self.query_one("#agents").border_title = "Agents · Enter opens one · n starts one"
        inbox = self.query_one("#inbox")
        inbox.border_title = "Inbox · y approve · d deny · p feedback · x dismiss · Enter opens"
        inbox.display = False

    def show_inbox(self, items: list[Item]) -> None:
        self.items = items
        self.inbox_count = len(items)
        panel = self.query_one("#inbox", InboxList)
        panel.display = bool(items)
        names = {p.box.id: p.box.name for p in self.fleet}
        fill(panel, [inbox_row(item, names) for item in items], "",
             min(panel.highlighted or 0, max(len(items) - 1, 0)))
        self.show_cards()

    def item(self) -> Item | None:
        index = self.query_one("#inbox", InboxList).highlighted
        return self.items[index] if index is not None and index < len(self.items) else None

    def show_cards(self) -> None:
        for index, (label, value) in enumerate(metrics(self.fleet, self.inbox_count)):
            card = Text.assemble((value, "bold"), "\n", (label, "dim"))
            self.query_one(f"#metric-{index}", Static).update(card)

    def show(self, fleet: list[Pick], now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        panel = self.query_one("#agents", OptionList)
        keep = self.key_at(panel.highlighted)  # from the old fleet, so the cursor stays put
        self.fleet = fleet
        self.show_cards()
        ids = [p.box.id for p in fleet]
        rows = [agent_row(p, now) for p in fleet]
        fill(panel, rows, "No agents. Press n to start one.",
             ids.index(keep) if keep in ids else 0)

    def key_at(self, index: int | None) -> str | None:
        return self.fleet[index].box.id if index is not None and index < len(self.fleet) else None

    def copy_text(self) -> str:
        return self.key_at(self.query_one("#agents", OptionList).highlighted) or ""

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if event.option_list.id == "inbox":
            self.post_message(self.Acted("open"))
        elif event.option_index < len(self.fleet):
            self.post_message(self.Opened(self.fleet[event.option_index]))
