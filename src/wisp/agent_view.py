"""An agent's view: its results, artifacts, logs, and a shell on its sprite.

The agent has exactly one sprite, so this view is both. Keys act on the agent,
and the footer shows only the ones that fit what it's doing. A sleeping sprite
wakes by itself when something reads it (messaging, the shell, artifacts, logs).
"""

from datetime import UTC, datetime
from functools import partial

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, RichLog, Static, TabbedContent, TabPane

from wisp.artifacts_pane import ArtifactsPane
from wisp.console import Console
from wisp.core import error_text
from wisp.dashboard import fill, result_rows, status
from wisp.message_bar import MessageBar, ResultScreen
from wisp.sprites import Sprites
from wisp.view import Pick, render_line

SHELL_HINT = "Press c for a shell on this agent's sprite. ctrl+] leaves it; it keeps running."


def info(pick: Pick) -> Text:
    box, agent = pick.box, pick.agent
    model = f"  model {agent.model}" if agent and agent.model else ""
    repo = box.labels.get("wisp/repo", "")
    return Text.assemble(status(pick, datetime.now(UTC)), "  ",
                         ((agent.harness if agent else "") or "", "bold"),
                         (f"{model}  {repo}  sprite {box.name} ({box.state})", "dim"))


class AgentScreen(Screen):
    BINDINGS = [Binding("escape", "back", "Home"),
                Binding("y", "run('approve')", "Approve"),
                Binding("d", "run('deny')", "Deny"),
                Binding("r", "run('continue_agent')", "Continue"),
                Binding("t", "run('steer')", "Steer"),
                Binding("s", "run('stop_agent')", "Stop"),
                Binding("p", "run('prompt')", "Feedback"),
                Binding("c", "run('shell')", "Shell"),
                Binding("v", "tab('artifacts')", "Artifacts"),
                Binding("l", "tab('logs')", "Logs"),
                Binding("o", "run('desktop')", "Open URL"),
                Binding("S", "run('checkpoints')", "Checkpoints"),
                Binding("right_square_bracket", "run('next_inbox')", "Next in inbox"),
                Binding("x", "run('close_agent')", "Close"),
                Binding("1", "tab('results')", "Results", show=False),
                Binding("2", "tab('artifacts')", "Artifacts", show=False),
                Binding("3", "tab('logs')", "Logs", show=False),
                Binding("4", "tab('shell')", "Shell", show=False)]
    # Keys that only make sense in one state are hidden in the other.
    WHEN_WORKING = {"steer", "stop_agent"}
    WHEN_WAITING = {"approve", "deny", "continue_agent"}
    NEED_AGENT = {"prompt"} | WHEN_WORKING | WHEN_WAITING

    def __init__(self, pick: Pick, sprites: Sprites):
        super().__init__()
        self.target, self.sprites = pick, sprites
        self.replies: list[str] = []
        self.log_text = ""  # the Logs tab as plain text, for copying

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="agent-info")
        with TabbedContent(id="tabs"):
            with TabPane("Results", id="results"):
                yield OptionList(id="result-list")
            with TabPane("Artifacts", id="artifacts"):
                yield ArtifactsPane(self.target.box, self.sprites, self.agents())
            with TabPane("Logs", id="logs"):
                yield RichLog(id="log-view", wrap=True)
            with TabPane("Shell", id="shell"):
                yield Static(SHELL_HINT, id="shell-hint")
        yield MessageBar(self.sprites)
        yield Footer()

    def agents(self) -> list:
        return [self.target.agent] if self.target.agent else []

    def on_mount(self) -> None:
        self.update(self.target)
        self.query_one("#result-list").focus()

    def update(self, pick: Pick) -> None:
        """Fresh data from the app's refresh."""
        self.target = pick
        box, agent = pick.box, pick.agent
        self.sub_title = box.labels.get("wisp/task") or (agent.preview if agent else "") or box.name
        self.query_one("#agent-info", Static).update(info(pick))
        self.query_one(MessageBar).set_target(pick if agent else None)
        self.query_one(ArtifactsPane).agents = self.agents()
        rows = result_rows(pick)
        self.replies = [text for _, text in rows]
        panel = self.query_one("#result-list", OptionList)
        fill(panel, [row for row, _ in rows], "No results yet.", panel.highlighted)
        self.refresh_bindings()  # its keys follow what it's doing

    def action_run(self, action: str) -> None:
        getattr(self.app, f"action_{action}")()

    def check_action(self, action: str, parameters: tuple) -> bool:
        if action != "run":
            return True
        name, agent = parameters[0], self.target.agent
        if name in self.NEED_AGENT and not agent:
            return False
        if name in self.WHEN_WORKING:
            return agent.running
        return not agent.running if name in self.WHEN_WAITING else True

    def commands(self) -> list[tuple[str, str, object]]:
        """This agent's keys, as palette commands: only the ones that fit what it's doing."""
        found = []
        for binding in self.BINDINGS:
            name, _, arg = binding.action.partition("(")
            arg = arg.strip("')")
            usable = name == "tab" or (name == "run" and self.check_action(name, (arg,)))
            if binding.show and usable:
                go = partial(getattr(self, f"action_{name}"), arg)
                found.append((binding.description.lower(), f"this agent ({binding.key})", go))
        return found

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "result-list" or event.option_index >= len(self.replies):
            return
        event.stop()
        self.app.push_screen(ResultScreen(self.sub_title, self.replies[event.option_index]))

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        """Artifacts and logs load when you look at them, so opening an agent never wakes its
        sprite."""
        if event.pane.id == "artifacts":
            self.query_one(ArtifactsPane).load()
        elif event.pane.id == "logs":
            self.load_logs()

    @work(thread=True, exclusive=True, group="logs")
    def load_logs(self) -> None:
        """The agent's conversation (prompts, replies, tool calls), then the setup output and
        Claude's stderr. Both live on the sprite, so reading them wakes it."""
        box, agent = self.target.box.id, self.target.agent
        try:
            lines = [render_line(line) for line in self.sprites.events(box, agent.id)] if agent else []
            run_log = self.sprites.run_log(box) or "Nothing yet."
        except Exception as error:  # noqa: BLE001 - shown, not raised
            lines, run_log = [Text(error_text(error), "red")], ""
        lines += [Text(""), Text("Setup and stderr", "bold"), Text(run_log)]
        self.app.call_from_thread(self.show_logs, lines)

    def show_logs(self, lines: list[Text]) -> None:
        self.log_text = "\n".join(line.plain for line in lines)
        log = self.query_one("#log-view", RichLog)
        log.clear()
        for line in lines:
            log.write(line)

    def copy_text(self) -> str:
        """The highlighted reply, or the artifact in the viewer."""
        active = self.query_one("#tabs", TabbedContent).active
        if active == "artifacts":
            return self.query_one(ArtifactsPane).shown
        if active == "logs":
            return self.log_text
        index = self.query_one("#result-list", OptionList).highlighted
        return self.replies[index] if index is not None and index < len(self.replies) else ""

    def action_tab(self, tab: str) -> None:
        self.query_one("#tabs", TabbedContent).active = tab

    # The shell

    def console(self) -> Console | None:
        found = self.query(Console)
        return found.first() if found else None

    def attach(self, console: Console) -> None:
        self.query_one("#shell-hint").display = False
        self.query_one("#shell", TabPane).mount(console)
        self.show_shell()

    def show_shell(self) -> None:
        self.action_tab("shell")
        if console := self.console():
            self.call_after_refresh(console.focus)

    def on_console_left(self) -> None:
        self.action_tab("results")
        self.query_one("#result-list").focus()

    def on_console_closed(self, message: Console.Closed) -> None:
        message.console.remove()
        self.query_one("#shell-hint").display = True
        self.notify("Shell closed.")

    def action_back(self) -> None:
        """From the message bar to the results; from the results to Home."""
        if self.query_one(MessageBar).has_focus_within:
            self.query_one("#result-list").focus()
        else:
            self.app.pop_screen()

    def close(self) -> None:
        if console := self.console():
            console.close()
