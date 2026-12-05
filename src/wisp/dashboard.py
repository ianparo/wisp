"""Home, the only screen: three numbers, the inbox, one line per agent, and the
highlighted agent's panel beside the list.

Each agent has exactly one sprite, so a line is both. The rules are plain
functions, so they are easy to test.
"""

from datetime import UTC, datetime
from functools import partial

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.widgets import ContentSwitcher, OptionList, Static

from wisp.agent_view import AgentPanel, panel_id
from wisp.inbox import Item
from wisp.view import Pick, fill, status

CARDS = 3  # agents working, in inbox, sprites running
INBOX_LOOKS = {"asks": ("?", "yellow"), "waiting": ("○", "cyan")}


def metrics(fleet: list[Pick], inbox: int = 0) -> list[tuple[str, str]]:
    working = sum(1 for p in fleet if p.agent and p.agent.running)
    return [
        ("agents working", str(working)),
        ("in inbox", str(inbox)),
        ("sprites running", str(sum(1 for p in fleet if p.box.live))),
    ]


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


class InboxList(OptionList):
    """The inbox on Home. Its keys act on the highlighted item."""

    BINDINGS = [Binding("y", "act('approve')", "Approve"), Binding("d", "act('deny')", "Deny"),
                Binding("p", "act('feedback')", "Feedback"),
                Binding("x", "act('dismiss')", "Dismiss")]

    def action_act(self, action: str) -> None:
        self.post_message(Dashboard.Acted(action))


class Dashboard(Vertical):
    """Home: the inbox, the agent list, and the highlighted agent's panel beside it.

    The agent keys live here, so they act on the highlighted agent wherever focus is on
    Home, except where a widget keeps a key for itself: the inbox, the message bar, the
    shell. The footer shows only the keys that fit what that agent is doing.
    """

    BINDINGS = [Binding("y", "run('approve')", "Approve"),
                Binding("d", "run('deny')", "Deny"),
                Binding("r", "run('continue_agent')", "Continue"),
                Binding("t", "run('steer')", "Steer"),
                Binding("s", "run('stop_agent')", "Stop"),
                Binding("p", "run('prompt')", "Feedback"),
                Binding("c", "run('shell')", "Console"),
                Binding("v", "tab('artifacts')", "Artifacts"),
                Binding("l", "tab('logs')", "Logs"),
                Binding("u", "run('serve')", "Serve"),
                Binding("e", "run('evidence')", "Evidence"),
                Binding("o", "run('desktop')", "Open URL"),
                Binding("S", "tab('checkpoints')", "Checkpoints"),
                Binding("right_square_bracket", "run('next_inbox')", "Next in inbox"),
                Binding("x", "run('close_agent')", "Destroy"),
                Binding("1", "tab('results')", "Results", show=False),
                Binding("2", "tab('artifacts')", "Artifacts", show=False),
                Binding("3", "tab('logs')", "Logs", show=False),
                Binding("4", "tab('shell')", "Console", show=False),
                Binding("5", "tab('checkpoints')", "Checkpoints", show=False)]
    # Keys that only make sense in one state are hidden in the other.
    WHEN_WORKING = {"steer", "stop_agent"}
    WHEN_WAITING = {"approve", "deny", "continue_agent"}

    class Acted(Message):
        """A key on the inbox: approve, deny, feedback, dismiss, or open."""

        def __init__(self, action: str):
            super().__init__()
            self.action = action

    def __init__(self, sprites, **kwargs):
        super().__init__(**kwargs)
        self.sprites = sprites
        self.fleet: list[Pick] = []
        self.items: list[Item] = []
        self.inbox_count = 0

    def compose(self) -> ComposeResult:
        with Horizontal(id="metrics"):
            for index in range(CARDS):
                yield Static(classes="metric", id=f"metric-{index}")
        yield InboxList(id="inbox")
        with Horizontal(id="main"):
            yield OptionList(id="agents")
            with ContentSwitcher(id="details", initial="no-agent"):
                yield Static("No agent highlighted. Press n to start one.", id="no-agent")

    def on_mount(self) -> None:
        self.query_one("#agents").border_title = "Agents · n starts one · Enter goes to its results"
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
        """New data: the agent rows, and every panel already made."""
        now = now or datetime.now(UTC)
        agents = self.query_one("#agents", OptionList)
        keep = self.key_at(agents.highlighted)  # from the old fleet, so the cursor stays put
        self.fleet = fleet
        self.show_cards()
        ids = [p.box.id for p in fleet]
        for panel in self.query(AgentPanel):
            pick = next((p for p in fleet if panel.id == panel_id(p.box.id)), None)
            if pick:
                panel.update(pick)
            else:  # its sprite is gone
                panel.close()
                panel.remove()
        fill(agents, [agent_row(p, now) for p in fleet], "No agents. Press n to start one.",
             ids.index(keep) if keep in ids else 0)
        self.show_panel()

    def key_at(self, index: int | None) -> str | None:
        return self.fleet[index].box.id if index is not None and index < len(self.fleet) else None

    # The highlighted agent

    def target(self) -> Pick | None:
        index = self.query_one("#agents", OptionList).highlighted
        return self.fleet[index] if index is not None and index < len(self.fleet) else None

    def panel(self) -> AgentPanel | None:
        """The highlighted agent's panel, made the first time it's shown."""
        pick = self.target()
        if not pick:
            return None
        found = self.query(f"#{panel_id(pick.box.id)}")
        if found:
            return found.first(AgentPanel)
        panel = AgentPanel(pick, self.sprites)
        self.query_one(ContentSwitcher).mount(panel)
        return panel

    def show_panel(self) -> None:
        panel = self.panel()
        self.query_one(ContentSwitcher).current = panel.id if panel else "no-agent"
        self.refresh_bindings()  # its keys follow what the agent is doing

    def select(self, box_id: str) -> AgentPanel | None:
        """Highlight this agent, and show its panel."""
        ids = [p.box.id for p in self.fleet]
        if box_id not in ids:
            return None
        self.query_one("#agents", OptionList).highlighted = ids.index(box_id)
        self.show_panel()
        return self.panel()

    def drop(self, box_id: str) -> None:
        """Stop a closed agent's shell. Its panel goes once its sprite leaves the list."""
        for panel in self.query(f"#{panel_id(box_id)}"):
            panel.close()

    def close(self) -> None:
        for panel in self.query(AgentPanel):
            panel.close()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_list.id == "agents":
            self.show_panel()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "inbox":
            event.stop()
            self.post_message(self.Acted("open"))
        elif event.option_list.id == "agents" and (panel := self.panel()):
            event.stop()
            panel.focus_results()

    # Keys on the highlighted agent

    def action_run(self, action: str) -> None:
        getattr(self.app, f"action_{action}")()

    def action_tab(self, tab: str) -> None:
        if panel := self.panel():
            panel.show_tab(tab, focus=True)

    def check_action(self, action: str, parameters: tuple) -> bool:
        if action not in ("run", "tab"):
            return True
        pick = self.target()
        if not pick:
            return False
        name, agent = parameters[0], pick.agent
        if name in self.WHEN_WORKING | self.WHEN_WAITING | {"prompt"} and not agent:
            return False
        if name in self.WHEN_WORKING:
            return agent.running
        return not agent.running if name in self.WHEN_WAITING else True

    def commands(self) -> list[tuple[str, str, object]]:
        """The highlighted agent's keys, as palette commands: only the ones that fit."""
        found = []
        for binding in self.BINDINGS:
            name, _, arg = binding.action.partition("(")
            arg = arg.strip("')")
            if binding.show and self.check_action(name, (arg,)):
                go = partial(getattr(self, f"action_{name}"), arg)
                found.append((binding.description.lower(), f"highlighted agent ({binding.key})", go))
        return found

    def copy_text(self) -> str:
        """What the panel shows when it has focus, else the highlighted sprite's name."""
        panel = self.panel()
        if panel and panel.has_focus_within:
            return panel.copy_text()
        pick = self.target()
        return pick.box.id if pick else ""
