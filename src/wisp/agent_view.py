"""The highlighted agent's details, beside the agent list on Home.

Results, the transcript, artifacts, and a console on its sprite. The details
follow the list's cursor. Each agent keeps its own console while you move around,
so a console you opened is still there when you come back. Anything that reads
the sprite (the transcript, artifacts, the console) starts it if it's cold.
"""

from datetime import UTC, datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import OptionList, RichLog, Static, TabbedContent, TabPane
from textual.worker import get_current_worker

from wisp.artifacts_pane import ArtifactsPane
from wisp.console import Console
from wisp.core import Line, error_text
from wisp.dashboard import fill, result_rows, status
from wisp.dialogs import ResultScreen
from wisp.sprites import Sprites
from wisp.view import Pick, render_line

SHELL_HINT = "Press c for a console on this agent's sprite. ctrl+] leaves it; it keeps running."
NO_AGENT = "Start an agent with n, or select one in Agents."


def info(pick: Pick) -> Text:
    box, agent = pick.box, pick.agent
    model = f"  model {agent.model}" if agent and agent.model else ""
    repo = box.labels.get("wisp/repo", "")
    return Text.assemble(status(pick, datetime.now(UTC)), "  ",
                         ((agent.harness if agent else "") or "", "bold"),
                         (f"{model}  {repo}  sprite {box.name} ({box.state})", "dim"))


def task_of(pick: Pick) -> str:
    agent = pick.agent
    return pick.box.labels.get("wisp/task") or (agent.preview if agent else "") or pick.box.name


class SessionView(RichLog):
    """An agent's session, loaded whole, then followed while its sprite runs.

    It shows what the agent did: its text and one line per tool call. A sprite that
    isn't running is followed for nothing, so this never starts one.
    """

    def __init__(self, sprites: Sprites, outputs: bool = False, **kwargs):
        super().__init__(wrap=True, **kwargs)
        self.sprites, self.outputs = sprites, outputs
        self.entries: dict[str, Line] = {}  # keyed by event, or by message while it streams
        self.box: str | None = None  # the sprite this view is following

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.entries.values())

    def reset(self, box: str | None) -> None:
        self.box = box
        self.show({})

    @work(thread=True, exclusive=True, group="session")
    def load(self, pick: Pick) -> None:
        if not pick.agent:
            return
        box, agent = pick.box.id, pick.agent.id
        try:
            history = dict(self.sprites.events(box, agent, self.outputs))
        except Exception as error:  # noqa: BLE001 - shown, not raised
            history = {"error": Line("error", error_text(error))}
        self.app.call_from_thread(self.show, history)
        if pick.box.live:
            self.stream(box, agent)

    def stream(self, box: str, agent: str) -> None:
        worker = get_current_worker()
        try:
            for key, line, replaces in self.sprites.follow(box, agent, self.outputs):
                if worker.is_cancelled:
                    return
                if self.box != box:
                    return  # the cursor moved on; the next read of the log brings us here
                self.app.call_from_thread(self.add, key, line, replaces)
        except Exception as error:  # noqa: BLE001 - a dropped connection is shown, not raised
            if self.box == box and not worker.is_cancelled:
                self.app.call_from_thread(self.add, "error", Line("error", error_text(error)), ())

    def add(self, key: str, line: Line, replaces: tuple[str, ...]) -> None:
        for old in replaces:
            self.entries.pop(old, None)
        self.entries[key] = line
        self.show(self.entries)

    def show(self, entries: dict[str, Line]) -> None:
        # ponytail: redraws the whole log per change; append-only redraw if long sessions lag
        self.entries = dict(entries)
        self.clear()
        for line in self.entries.values():
            self.write(render_line(line))


class AgentDetails(Vertical):
    def __init__(self, sprites: Sprites, **kwargs):
        super().__init__(**kwargs)
        self.sprites = sprites
        self.target: Pick | None = None
        self.consoles: dict[str, Console] = {}  # sprite name -> its console, kept while away
        self.replies: list[str] = []

    def compose(self) -> ComposeResult:
        yield Static(NO_AGENT, id="agent-info")
        with TabbedContent(id="tabs"):
            with TabPane("Results", id="results"):
                yield OptionList(id="result-list")
            with TabPane("Transcript", id="transcript"):
                yield SessionView(self.sprites, id="transcript-view")
            with TabPane("Artifacts", id="artifacts"):
                yield ArtifactsPane(None, self.sprites, [])
            with TabPane("Console", id="shell"):
                yield Static(SHELL_HINT, id="shell-hint")

    def show(self, pick: Pick | None) -> None:
        """Follow the list: a new agent resets what belongs to the last one."""
        before = self.target.box.id if self.target else None
        if pick is None or pick.box.id != before:
            self.target = pick
            self.switched()
        self.query_one("#tabs").display = pick is not None  # nothing to show until one is picked
        if pick:
            self.update(pick)
        else:
            self.query_one("#agent-info", Static).update(NO_AGENT)

    def switched(self) -> None:
        box = self.target.box if self.target else None
        agents = [self.target.agent] if self.target and self.target.agent else []
        self.query_one(ArtifactsPane).retarget(box, agents)
        for view in self.query(SessionView):
            view.reset(box.id if box else None)
        for box_id, console in self.consoles.items():
            console.display = bool(box) and box_id == box.id
        self.query_one("#shell-hint").display = not self.console()
        self.reload_tab()

    def update(self, pick: Pick) -> None:
        """Fresh data for the agent already shown."""
        self.target = pick
        self.query_one("#agent-info", Static).update(info(pick))
        rows = result_rows(pick)
        replies = [text for _, text in rows]
        if replies == self.replies and self.query_one("#result-list", OptionList).option_count:
            return  # nothing new: rebuilding the list would only make it flash
        self.replies = replies
        panel = self.query_one("#result-list", OptionList)
        fill(panel, [row for row, _ in rows], "No results yet.", panel.highlighted)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "result-list" or event.option_index >= len(self.replies):
            return
        event.stop()
        self.app.push_screen(ResultScreen(task_of(self.target), self.replies[event.option_index]))

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        self.reload_tab()

    def reload_tab(self) -> None:
        """Artifacts and the transcript load when you look at them, so moving the cursor
        never starts a sprite."""
        active = self.query_one("#tabs", TabbedContent).active
        if not self.target:
            return
        loaders = {"artifacts": lambda: self.query_one(ArtifactsPane).load(),
                   "transcript": lambda: self.query_one("#transcript-view").load(self.target)}
        if active in loaders:
            loaders[active]()

    def copy_text(self) -> str:
        """The highlighted reply, the artifact in the viewer, or the logs."""
        active = self.query_one("#tabs", TabbedContent).active
        if active == "artifacts":
            return self.query_one(ArtifactsPane).shown
        if active == "transcript":
            return self.query_one("#transcript-view", SessionView).text
        index = self.query_one("#result-list", OptionList).highlighted
        return self.replies[index] if index is not None and index < len(self.replies) else ""

    def action_tab(self, tab: str) -> None:
        self.query_one("#tabs", TabbedContent).active = tab

    def focus_results(self) -> None:
        self.action_tab("results")
        self.query_one("#result-list").focus()

    # The shell: one per agent, kept while the cursor is elsewhere

    def console(self) -> Console | None:
        return self.consoles.get(self.target.box.id) if self.target else None

    def attach(self, box_id: str, console: Console) -> None:
        self.consoles[box_id] = console
        self.query_one("#shell", TabPane).mount(console)
        console.display = bool(self.target) and self.target.box.id == box_id
        if console.display:
            self.query_one("#shell-hint").display = False
            self.show_shell()

    def show_shell(self) -> None:
        self.action_tab("shell")
        if console := self.console():
            self.call_after_refresh(console.focus)

    def on_console_left(self) -> None:
        self.focus_results()

    def on_console_closed(self, message: Console.Closed) -> None:
        self.consoles = {k: c for k, c in self.consoles.items() if c is not message.console}
        message.console.remove()
        self.query_one("#shell-hint").display = not self.console()
        self.notify("Console closed.")

    def forget(self, box_id: str) -> None:
        """The agent is closed: end its shell."""
        if console := self.consoles.pop(box_id, None):
            console.close()
            console.remove()

    def close_all(self) -> None:
        for console in self.consoles.values():
            console.close()
