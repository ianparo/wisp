"""Wisp: your Claude Code agents, each with exactly one sprite.

One screen. The left lists every agent; the right shows the highlighted agent's
results, transcript, artifacts, and console. The agent keys act on the
highlighted agent; prompts and steers go in dialogs. `n` starts an agent, which
creates its sprite, and `x` destroys it. A sprite goes cold by itself once its
agent is idle, and starts again when something reads it. Polling never reads a
sprite that isn't running.
"""

import shutil
import subprocess
import webbrowser
from dataclasses import replace
from functools import partial

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Footer, Header, OptionList

from wisp.agent_form import AgentForm, Choices
from wisp.agent_view import AgentDetails
from wisp.config import Settings
from wisp.console import Console
from wisp.core import Box, Order, error_text
from wisp.dashboard import Dashboard
from wisp.dialogs import Ask, Confirm, ResultScreen
from wisp.find import Navigate
from wisp.logs import LOGS, save_logs
from wisp.sprites import Sprites
from wisp.view import Pick, search_text

# The highlighted agent's keys. Those that fit only one state hide in the other.
AGENT_KEYS = [Binding("p", "prompt", "Prompt"), Binding("t", "steer", "Steer"),
              Binding("i", "stop_agent", "Interrupt"),
              Binding("c", "shell", "Console"), Binding("w", "tab('transcript')", "Transcript"),
              Binding("v", "tab('artifacts')", "Artifacts"),
              Binding("o", "desktop", "Open URL"),
              Binding("u", "uat", "UAT"),
              Binding("x", "close_agent", "Destroy"),
              Binding("1", "tab('results')", "Results", show=False),
              Binding("2", "tab('transcript')", "Transcript", show=False),
              Binding("3", "tab('artifacts')", "Artifacts", show=False),
              Binding("4", "tab('shell')", "Console", show=False),
              Binding("escape", "back", "Agents", show=False)]
AGENT_ACTIONS = {b.action.partition("(")[0] for b in AGENT_KEYS}
WHEN_WORKING = {"steer", "stop_agent"}
NEED_AGENT = {"prompt"} | WHEN_WORKING


def finished_turn(pick: Pick) -> tuple | None:
    """A key for the agent's turn, once that turn is over and while its sprite still runs
    (reading a sprite that isn't running would start it)."""
    if not pick.finished:
        return None
    agent = pick.agent
    return pick.box.id, agent.id, agent.prompts, len(agent.results)


def state_fits(action: str, running: bool) -> bool:
    return running if action in WHEN_WORKING else True


class Wisp(App):
    TITLE = "Wisp"
    COMMANDS = {Navigate}  # only Wisp's own commands, none of Textual's system ones
    CSS = """
    #home { height: 1fr; }
    #dashboard { width: 40; height: 1fr; }
    #details { width: 1fr; height: 1fr; border: round $panel-lighten-2; }
    #agents { height: 1fr; border: round $panel-lighten-2; }
    #agent-info { height: 1; padding: 0 1; }
    #tabs { height: 1fr; }
    #tabs OptionList { height: 1fr; border: none; }
    #result { width: 90%; height: 85%; padding: 1 2; background: $panel; border: tall $accent; }
    ResultScreen { align: center middle; }
    Ask, Confirm { align: center middle; }
    #confirm { width: 70; height: auto; padding: 1 2; background: $panel; border: tall $error; }
    #confirm Label { width: 1fr; }
    #confirm .buttons { height: auto; margin-top: 1; align: right middle; }
    #confirm Button { margin-left: 2; }
    #ask { width: 70; height: auto; padding: 1 2; background: $panel; border: tall $accent; }
    AgentForm { align: center middle; }
    #agent-form { width: 80; height: auto; padding: 1 2; background: $panel; border: tall $accent; }
    #agent-form #title { text-style: bold; margin-bottom: 1; }
    #agent-form .hint { color: $text-muted; margin-top: 1; }
    """
    BINDINGS = [
        Binding("n", "new_agent", "New agent"),
        Binding("C", "copy", "Copy"),
        Binding("slash", "command_palette", "Find"),
        Binding("q", "quit", "Quit"),
        *AGENT_KEYS,
    ]

    def __init__(self, sprites: Sprites, settings: Settings, poll_seconds: float = 5.0):
        super().__init__()
        self.sprites = sprites
        self.settings = settings
        self.poll_seconds = poll_seconds
        self.last = Order(prompt="")  # the form remembers your model
        self.repos: list[str] | None = []  # owner/name from gh; None when gh failed
        self.fleet: list[Pick] = []  # one per sprite, from the last refresh
        self.results: dict[str, tuple] = {}  # agent id -> ((prompts, running), its results)
        self.saved: set[tuple] = set()  # turns whose logs are already on disk
        self.details = AgentDetails(sprites, id="details")  # kept: unmount still needs it

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="home"):
            yield Dashboard(id="dashboard")
            yield self.details
        yield Footer()



    def on_mount(self) -> None:
        self.theme = "rose-pine-dawn"
        self.reload()
        self.load_repos()
        self.set_interval(self.poll_seconds, self.reload)

    def on_unmount(self) -> None:
        self.details.close_all()

    # Loading

    def _call(self, fn, *args):
        """Run a Sprites call in a worker thread. Show failures instead of crashing."""
        try:
            return True, fn(*args)
        except Exception as error:  # noqa: BLE001 - every API failure goes to the user
            self.call_from_thread(self.notify, error_text(error), title="Wisp", severity="error")
            return False, None

    @work(thread=True, group="repos")
    def load_repos(self) -> None:
        ok, repos = self._call(self.settings.repos)
        self.call_from_thread(self.repos_loaded, repos if ok else None)

    def repos_loaded(self, repos: list[str] | None) -> None:
        self.repos = repos
        if isinstance(self.screen, AgentForm) and repos:
            self.screen.set_repos(repos)

    def _pick_for(self, box: Box) -> Pick:
        """The sprite with its agent, and every reply that agent wrote.

        Replies are read again only when a running sprite shows a new turn. A sprite that
        isn't running keeps the replies last seen, because reading it would start it.
        """
        ok, agent = self._call(self.sprites.agent_of, box)
        if not ok:  # a failed read keeps what was shown, so the details don't blank
            last = self.find(box.id)
            return Pick(box, last.agent if last else None)
        if not agent:
            return Pick(box)
        turn, seen = self.results.get(agent.id, (None, ()))
        now = (agent.prompts, agent.running)
        if box.live and now != turn:
            ok, results = self._call(self.sprites.results, box.id, agent.id)
            if ok:  # else keep the replies last seen, and read again next time
                seen = tuple(results)
                self.results[agent.id] = (now, seen)
        return Pick(box, replace(agent, results=seen))

    @work(thread=True, exclusive=True, group="load")
    def reload(self) -> None:
        ok, boxes = self._call(self.sprites.boxes)
        if ok:
            self.call_from_thread(self._show_fleet, [self._pick_for(box) for box in boxes])

    def _show_fleet(self, fleet: list[Pick]) -> None:
        """New data everywhere: the list and the highlighted agent's details."""
        self.fleet = fleet
        dashboard = self.query_one(Dashboard)
        dashboard.show(fleet)
        self.save_finished_turns(fleet)
        shown = self.details.target.box.id if self.details.target else None
        self.show_details(shown if self.find(shown) else dashboard.highlighted_box())

    def save_finished_turns(self, fleet: list[Pick]) -> None:
        """Each finished turn's logs go to the local logs folder, once."""
        finished = {turn: pick for pick in fleet if (turn := finished_turn(pick))}
        for turn in finished.keys() - self.saved:
            self.saved.add(turn)
            self.save_logs(finished[turn])

    @work(thread=True, group="save-logs")
    def save_logs(self, pick: Pick) -> None:
        self._call(save_logs, self.sprites, pick, LOGS)

    def find(self, box_id: str | None) -> Pick | None:
        return next((p for p in self.fleet if p.box.id == box_id), None)

    def show_details(self, box_id: str | None) -> None:
        self.details.show(self.find(box_id))
        self.refresh_bindings()  # the agent keys follow what it's doing

    def on_dashboard_highlighted(self, message: Dashboard.Highlighted) -> None:
        self.show_details(message.box_id)

    def on_dashboard_opened(self, message: Dashboard.Opened) -> None:
        self.open_agent(message.pick.box.id)

    def open_agent(self, box_id: str) -> Pick | None:
        """Highlight the agent, show its details, and move the cursor into its results."""
        pick = self.find(box_id)
        if pick is None:
            return None
        while len(self.screen_stack) > 1:
            self.pop_screen()
        self.query_one(Dashboard).select(box_id)
        self.show_details(box_id)
        self.details.focus_results()
        return pick

    def action_back(self) -> None:
        """From the details back to the agent list."""
        self.query_one("#agents", OptionList).focus()

    def action_tab(self, tab: str) -> None:
        self.details.action_tab(tab)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        """Agent keys work on Home only, on a highlighted agent, in the state they fit."""
        if action not in AGENT_ACTIONS:
            return True
        return self.screen is self.screen_stack[0] and self.fits(action)

    def fits(self, action: str) -> bool:
        """Whether this key makes sense for the highlighted agent right now."""
        target = self.details.target
        if not target:
            return False
        if not target.agent:
            return action not in NEED_AGENT
        return state_fits(action, target.agent.running)

    def agent_commands(self) -> list[tuple[str, str, object]]:
        """The highlighted agent's keys, as palette commands: only the ones that fit."""
        found = []
        for binding in AGENT_KEYS:
            name, _, arg = binding.action.partition("(")
            if binding.show and self.fits(name):
                go = getattr(self, f"action_{name}")
                run = partial(go, arg.strip("')")) if arg else go
                found.append((binding.description.lower(), f"highlighted agent ({binding.key})",
                              run))
        return found

    def entries(self) -> list[tuple[str, str, object]]:
        """What search offers: the highlighted agent's commands, the global commands,
        every agent, and a console for every agent."""
        found = self.agent_commands()
        found.append(("new agent", "start an agent with its own sprite (n)",
                      self.action_new_agent))
        for pick in self.fleet:
            text = search_text(pick) if pick.agent else f"sprite {pick.box.name}"
            found.append((text, "open", partial(self.open_agent, pick.box.id)))
            found.append((f"console {pick.box.name}", "a console inside Wisp",
                          partial(self.open_shell, pick.box.id)))
        return found

    def open_shell(self, box_id: str) -> None:
        if self.open_agent(box_id):
            self.call_after_refresh(self.action_shell)

    def action_copy(self) -> None:
        """Copy what's in front of you: a reply, an artifact, the transcript, or a sprite name."""
        if hasattr(self.screen, "copy_text"):
            source = self.screen
        elif self.details.has_focus_within:
            source = self.details
        else:
            source = self.query_one(Dashboard)
        text = source.copy_text()
        if not text:
            self.notify("Nothing to copy here.", severity="warning")
            return
        self.copy_to_clipboard(text)  # the terminal's clipboard (OSC 52), where it works
        if shutil.which("pbcopy"):  # macOS, in any terminal
            subprocess.run(["pbcopy"], input=text, text=True, check=False)
        self.notify(f"Copied {len(text)} characters.")

    # The target

    def _pick(self) -> Pick | None:
        """The highlighted agent, with its sprite."""
        return self.details.target

    def _agent(self) -> Pick | None:
        pick = self._pick()
        return pick if pick and pick.agent else None

    def _ask(self, question: str, then, value: str = "") -> None:
        self.push_screen(Ask(question, value), lambda answer: answer and then(answer))

    @work(thread=True)
    def _act(self, done: str, fn, *args) -> None:
        ok, _ = self._call(fn, *args)
        if ok:
            self.call_from_thread(self.notify, done)
            self.call_from_thread(self.reload)

    def action_new_agent(self) -> None:
        """A new agent, with its own new sprite, set up by its repo's setup command."""
        def start(order: Order | None) -> None:
            if order:
                order = replace(order, tools=self.settings.setup,
                                setup=self.settings.commands_for(order.repo).setup)
                self.last = replace(self.last, model=order.model)
                self.notify("Starting an agent. Its sprite is being made, which takes a moment.")
                self._act("Agent started", self.sprites.start_agent, order)
        form = AgentForm("New agent", self.last, Choices(self.repos))
        self.push_screen(form, start)

    def action_stop_agent(self) -> None:
        if p := self._agent():
            self._act("Agent interrupted", self.sprites.interrupt, p.box.id, p.agent.id)

    def action_prompt(self) -> None:
        """A follow-up prompt, in a dialog. A cold sprite starts for it."""
        if p := self._agent():
            self._ask(f"Prompt for {p.box.name}", lambda text: self._act(
                "Prompt sent", self.sprites.prompt, p.box.id, p.agent, text))

    def action_steer(self) -> None:
        """Steer the turn that's running, in a dialog."""
        if p := self._agent():
            self._ask(f"Steer {p.box.name}'s running turn", lambda text: self._act(
                "Steer sent", self.sprites.steer, p.box.id, p.agent.id, text))

    @work(thread=True)
    def action_close_agent(self) -> None:
        """Close the agent: its sprite is destroyed, and with it anything not pushed."""
        pick = self.call_from_thread(self._pick)
        if not pick:
            return
        changed = []
        if pick.box.live:
            ok, items = self._call(self.sprites.artifacts, pick.box.id)
            changed = [a.title for a in items if a.kind == "diff"] if ok else []
        warning = f"\n\nUnpushed changes in: {', '.join(changed)}." if changed else ""
        question = f"Destroy this agent's sprite {pick.box.name}? It's gone for good.{warning}"
        dialog = Confirm(question, "Destroy sprite")
        self.call_from_thread(self.push_screen, dialog, lambda yes: yes and self._close(pick))

    def _close(self, pick: Pick) -> None:
        self._act(f"Destroying {pick.box.name}. Its logs are in {LOGS / pick.box.name}",
                  self._save_then_delete, pick)
        self.details.forget(pick.box.id)

    def _save_then_delete(self, pick: Pick) -> None:
        """Destroying a sprite erases its log, so the agent's logs are saved first."""
        if pick.agent:
            save_logs(self.sprites, pick, LOGS)
        self.sprites.delete(pick.box.id)

    @work(thread=True)
    def action_shell(self) -> None:
        """The Console tab: `fly sprites console` on the agent's sprite, inside Wisp."""
        pick, view = self.call_from_thread(lambda: (self._pick(), self.details))
        if not pick:
            return
        if view.console():
            self.call_from_thread(view.show_shell)
            return
        console = Console(self.sprites.shell(pick.box.id), f"console {pick.box.name}")
        self.call_from_thread(view.attach, pick.box.id, console)

    @work(thread=True)
    def action_desktop(self) -> None:
        """Open the sprite's URL in the browser."""
        pick = self.call_from_thread(self._pick)
        if not pick:
            return
        ok, url = self._call(self.sprites.desktop_url, pick.box.id)
        if ok and url:
            webbrowser.open(url)
        elif ok:
            self.call_from_thread(self.notify, "Nothing to open yet. Try again.")

    def action_uat(self) -> None:
        """Serve the highlighted agent's repo for UAT, with the repo's own serve command."""
        if not (pick := self._pick()):
            return
        repo = pick.box.labels.get("wisp/repo", "")
        commands = self.settings.commands_for(repo)
        if not commands.servable:
            self.notify(f'Add serve and port under [repo."{repo or "owner/name"}"] in the config.',
                        severity="warning")
            return
        self.notify("Serving for UAT…")
        self._serve(pick, commands)

    @work(thread=True, group="uat")
    def _serve(self, pick: Pick, commands) -> None:
        ok, url = self._call(self.sprites.serve, pick.box.id, commands.serve, commands.port)
        if ok:
            who = ("Anyone holding the URL can open the app" if self.settings.public_url else
                   "The URL needs a Sprites login in your org; set public_url = true to share "
                   "it with testers outside it")
            text = f"{url}\n\n{who}. Press C to copy it."
            self.call_from_thread(self.push_screen, ResultScreen(f"UAT: {pick.box.name}", text))
