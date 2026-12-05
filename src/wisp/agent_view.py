"""An agent's details, as a panel on Home: results, artifacts, logs, a shell, checkpoints.

Home keeps one panel per agent, made the first time you highlight it, so its shell
keeps running while you look at another agent. The keys that act on the agent live
on the dashboard, so they work wherever the agent list or this panel has focus. A
sleeping sprite wakes by itself when something reads it (messaging, the shell,
artifacts, logs, checkpoints).
"""

from datetime import UTC, datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import OptionList, RichLog, Static, TabbedContent, TabPane

from wisp.artifacts_pane import ArtifactsPane
from wisp.checkpoints_view import CheckpointsPane
from wisp.console import Console
from wisp.core import error_text
from wisp.message_bar import MessageBar, ResultScreen
from wisp.sprites import Sprites
from wisp.view import Pick, fill, render_line, result_rows, status

SHELL_HINT = "Press c for this sprite's console. ctrl+] leaves it; it keeps running."


def info(pick: Pick) -> Text:
    box, agent = pick.box, pick.agent
    model = f"  model {agent.model}" if agent and agent.model else ""
    repo = box.labels.get("wisp/repo", "")
    return Text.assemble(status(pick, datetime.now(UTC)), "  ",
                         ((agent.harness if agent else "") or "", "bold"),
                         (f"{model}  {repo}  sprite {box.name} ({box.state})", "dim"))


def panel_id(box_id: str) -> str:
    return f"agent-{box_id}"


class AgentPanel(Vertical):
    DEFAULT_CSS = """
    AgentPanel { height: 1fr; }
    AgentPanel #agent-info { height: 1; padding: 0 1; }
    AgentPanel TabbedContent { height: 1fr; }
    AgentPanel OptionList { height: 1fr; border: none; }
    """
    BINDINGS = [Binding("escape", "back", "Agents")]

    def __init__(self, pick: Pick, sprites: Sprites):
        super().__init__(id=panel_id(pick.box.id))
        self.target, self.sprites = pick, sprites
        self.replies: list[str] = []
        self.log_text = ""  # the Logs tab as plain text, for copying
        self.ready = False  # its tabs exist; calls made before then wait in `waiting`
        self.waiting: list = []

    def compose(self) -> ComposeResult:
        yield Static(id="agent-info")
        with TabbedContent(id="tabs"):
            with TabPane("Results", id="results"):
                yield OptionList(id="result-list")
            with TabPane("Artifacts", id="artifacts"):
                yield ArtifactsPane(self.target.box, self.sprites, self.agents())
            with TabPane("Logs", id="logs"):
                yield RichLog(id="log-view", wrap=True)
            with TabPane("Console", id="shell"):
                yield Static(SHELL_HINT, id="shell-hint")
            with TabPane("Checkpoints", id="checkpoints"):
                yield CheckpointsPane(self.target.box.id)
        yield MessageBar(self.sprites)

    def agents(self) -> list:
        return [self.target.agent] if self.target.agent else []

    def on_mount(self) -> None:
        self.update(self.target)
        self.call_after_refresh(self.become_ready)

    def become_ready(self) -> None:
        self.ready = True
        for call in self.waiting:
            call()
        self.waiting.clear()

    def when_ready(self, call) -> None:
        """Run now, or once the tabs exist: a panel made a moment ago has none yet."""
        if self.ready:
            call()
        else:
            self.waiting.append(call)

    def update(self, pick: Pick) -> None:
        """Fresh data from the app's refresh."""
        self.target = pick
        self.query_one("#agent-info", Static).update(info(pick))
        self.query_one(MessageBar).set_target(pick if pick.agent else None)
        self.query_one(ArtifactsPane).agents = self.agents()
        rows = result_rows(pick)
        self.replies = [text for _, text in rows]
        panel = self.query_one("#result-list", OptionList)
        fill(panel, [row for row, _ in rows], "No results yet.", panel.highlighted)

    @property
    def title(self) -> str:
        box, agent = self.target.box, self.target.agent
        return box.labels.get("wisp/task") or (agent.preview if agent else "") or box.name

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "result-list" or event.option_index >= len(self.replies):
            return
        event.stop()
        self.app.push_screen(ResultScreen(self.title, self.replies[event.option_index]))

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        """Artifacts, logs, and checkpoints load when you look at them, so highlighting an
        agent never wakes its sprite."""
        loaders = {"artifacts": self.query_one(ArtifactsPane).load, "logs": self.load_logs,
                   "checkpoints": self.query_one(CheckpointsPane).load}
        if load := loaders.get(event.pane.id):
            load()

    @work(thread=True, exclusive=True, group="logs")
    def load_logs(self) -> None:
        """The agent's conversation (prompts, replies, tool calls), then the setup output and
        Claude's stderr. Both live on the sprite, so reading them wakes it."""
        box, agent = self.target.box.id, self.target.agent
        try:
            lines = [render_line(line) for line in self.sprites.events(box, agent.id)] if agent else []
            run_log = self.sprites.run_log(box) or "Nothing yet."
            served = self.sprites.serve_log(box) or "Not served yet. u serves it."
            evidence = self.sprites.evidence_log(box) or "No evidence yet. e records it."
        except Exception as error:  # noqa: BLE001 - shown, not raised
            lines, run_log, served, evidence = [Text(error_text(error), "red")], "", "", ""
        for title, text in (("Setup and stderr", run_log), ("Served on port 8080", served),
                            ("Evidence", evidence)):
            lines += [Text(""), Text(title, "bold"), Text(text)]
        self.app.call_from_thread(self.show_logs, lines)

    def show_logs(self, lines: list[Text]) -> None:
        self.log_text = "\n".join(line.plain for line in lines)
        log = self.query_one("#log-view", RichLog)
        log.clear()
        for line in lines:
            log.write(line)

    def copy_text(self) -> str:
        """The highlighted reply, the artifact in the viewer, or the logs."""
        active = self.query_one("#tabs", TabbedContent).active
        if active == "artifacts":
            return self.query_one(ArtifactsPane).shown
        if active == "logs":
            return self.log_text
        index = self.query_one("#result-list", OptionList).highlighted
        return self.replies[index] if index is not None and index < len(self.replies) else ""

    def show_tab(self, tab: str, focus: bool = False) -> None:
        """Show a tab. With focus, the first widget in it that takes focus gets it."""
        if not self.ready:
            self.when_ready(lambda: self.show_tab(tab, focus))
            return
        self.query_one("#tabs", TabbedContent).active = tab
        pane = self.query_one(f"#{tab}", TabPane)
        target = next((w for w in pane.query("*") if w.focusable), None) if focus else None
        if target:
            target.focus()

    def focus_results(self) -> None:
        self.show_tab("results", focus=True)

    def focus_message_bar(self) -> None:
        self.query_one(MessageBar).focus_input()

    # The shell

    def console(self) -> Console | None:
        found = self.query(Console)
        return found.first() if found else None

    def attach(self, console: Console) -> None:
        if not self.ready:
            self.when_ready(lambda: self.attach(console))
            return
        self.query_one("#shell-hint").display = False
        self.query_one("#shell", TabPane).mount(console)
        self.show_shell()

    def show_shell(self) -> None:
        self.show_tab("shell")
        if console := self.console():
            self.call_after_refresh(console.focus)

    def on_console_left(self) -> None:
        self.focus_results()

    def on_console_closed(self, message: Console.Closed) -> None:
        message.console.remove()
        self.query_one("#shell-hint").display = True
        self.notify("Console closed.")

    def action_back(self) -> None:
        """Back to the agent list, where the keys still act on this agent."""
        self.screen.query_one("#agents").focus()

    def close(self) -> None:
        if console := self.console():
            console.close()
