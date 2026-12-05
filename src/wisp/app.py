"""Wisp: your Claude Code agents, each with exactly one sprite.

Home lists every agent. `n` starts one, which creates its sprite; `Enter` opens
an agent's view (results, artifacts, logs, and a shell, with a message bar).
Closing an agent destroys its sprite. A sprite sleeps by itself once its agent
is idle, and wakes when something reads it. Polling never reads a sleeping one.
"""

import shutil
import subprocess
import webbrowser
from dataclasses import replace
from functools import partial

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widgets import Footer, Header

from wisp.agent_form import AgentForm
from wisp.artifacts_pane import ArtifactsPane
from wisp.config import Settings
from wisp.console import Console
from wisp.core import Box, Order, error_text
from wisp.dashboard import Dashboard
from wisp.dialogs import Ask, Confirm
from wisp.find import Navigate
from wisp.inbox import (
    DISMISSED_PATH,
    Item,
    all_items,
    inbox_items,
    load_dismissed,
    save_dismissed,
)
from wisp.sprites import Sprites
from wisp.view import Pick, search_text

APPROVE = "Approved. Go ahead."
DENY = "Denied. Don't do that."
RESUME_PROMPT = "Continue where you left off."


class Wisp(App):
    TITLE = "Wisp"
    COMMANDS = App.COMMANDS | {Navigate}
    CSS = """
    #dashboard { height: 1fr; }
    #metrics { height: 5; }
    .metric { width: 1fr; height: 5; border: round $panel-lighten-2; text-align: center;
              content-align: center middle; }
    #inbox { height: auto; max-height: 12; border: round $warning; }
    #main { height: 1fr; }
    #agents { width: 40%; height: 1fr; border: round $panel-lighten-2; }
    #details { width: 1fr; height: 1fr; }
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
    ]

    def __init__(self, sprites: Sprites, settings: Settings, poll_seconds: float = 5.0):
        super().__init__()
        self.sprites = sprites
        self.settings = settings
        self.poll_seconds = poll_seconds
        self.last = Order(prompt="")  # the form remembers your model
        self.repos: list[str] = []  # owner/name, from gh
        self.dismissed = load_dismissed(DISMISSED_PATH)
        self.fleet: list[Pick] = []  # one per sprite, from the last refresh
        self.results: dict[str, tuple] = {}  # agent id -> ((prompts, running), its results)

    def compose(self) -> ComposeResult:
        yield Header()
        yield Dashboard(self.sprites, id="dashboard")
        yield Footer()

    def on_mount(self) -> None:
        self.reload()
        self.load_repos()
        self.set_interval(self.poll_seconds, self.reload)

    def on_unmount(self) -> None:
        for dashboard in self.query(Dashboard):  # gone already if the app failed to start
            dashboard.close()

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
        self.repos = repos if ok else []

    def _pick_for(self, box: Box) -> Pick:
        """The sprite with its agent, and every reply that agent wrote.

        Replies are read again only when a running sprite shows a new turn. A sleeping
        sprite keeps the replies last seen, because reading it would wake it.
        """
        ok, agent = self._call(self.sprites.agent_of, box)
        if not (ok and agent):
            return Pick(box)
        turn, seen = self.results.get(agent.id, (None, ()))
        now = (agent.prompts, agent.running)
        if box.live and now != turn:
            ok, results = self._call(self.sprites.results, box.id, agent.id)
            if not ok:
                return Pick(box, agent)
            seen = tuple(results)
            self.results[agent.id] = (now, seen)
        return Pick(box, replace(agent, results=seen))

    @work(thread=True, exclusive=True, group="load")
    def reload(self) -> None:
        ok, boxes = self._call(self.sprites.boxes)
        if ok:
            self.call_from_thread(self._show_fleet, [self._pick_for(box) for box in boxes])

    def _show_fleet(self, fleet: list[Pick]) -> None:
        """New data on Home: the agent list, the panels, and the inbox."""
        self.fleet = fleet
        self.query_one(Dashboard).show(fleet)
        self.refresh_inbox()

    # The inbox: what needs you, on top of Home

    def refresh_inbox(self) -> None:
        items = inbox_items(self.fleet, self.dismissed)
        self.query_one(Dashboard).show_inbox(items)

    def on_dashboard_acted(self, message: Dashboard.Acted) -> None:
        item = self.query_one(Dashboard).item()
        if not item:
            return
        if message.action == "dismiss":
            self.dismiss(item)
        elif message.action == "open":
            self.open_item(item)
        elif pick := self._answerable(item):
            {"approve": self.approve, "deny": self.deny, "feedback": self.feedback}[
                message.action](pick)

    def _answerable(self, item: Item) -> Pick | None:
        """Only a finished turn has an agent to answer."""
        turn_over = item.kind in ("asks", "waiting")
        pick = next((p for p in self.fleet if p.box.id == item.box_id), None) if turn_over else None
        if pick:
            return pick
        self.notify("Nothing to answer there. x dismisses it.", severity="warning")
        return None

    def action_next_inbox(self) -> None:
        """Highlight the next agent with something in the inbox."""
        here = self._pick()
        current = here.box.id if here else None
        found = next((i for i in self.query_one(Dashboard).items
                      if i.box_id and i.box_id != current), None)
        if found:
            self.query_one(Dashboard).select(found.box_id)
        else:
            self.notify("Nothing else in the inbox.")

    def dismiss(self, item: Item) -> None:
        self.dismissed.add(item.key)
        keep = {i.key for i in all_items(self.fleet)}
        save_dismissed(DISMISSED_PATH, self.dismissed, keep)
        self.refresh_inbox()

    def open_item(self, item: Item) -> None:
        if item.box_id:
            self.open_agent(item.box_id)

    def open_agent(self, box_id: str):
        """Highlight the agent and put focus on its results."""
        panel = self.query_one(Dashboard).select(box_id)
        if panel:
            self.call_after_refresh(panel.focus_results)
        return panel

    def entries(self) -> list[tuple[str, str, object]]:
        """What search offers: the highlighted agent's commands, the global commands, every
        agent, and a shell for every agent."""
        found = self.query_one(Dashboard).commands()
        found.append(("new agent", "start an agent with its own sprite (n)", self.action_new_agent))
        for pick in self.fleet:
            text = search_text(pick) if pick.agent else f"sprite {pick.box.name}"
            found.append((text, "open", partial(self.open_agent, pick.box.id)))
            found.append((f"console {pick.box.name}", "the sprite's console inside Wisp",
                              partial(self.open_shell, pick.box.id)))
        return found

    def open_shell(self, box_id: str) -> None:
        if self.open_agent(box_id):
            self.call_after_refresh(self.action_shell)

    def action_copy(self) -> None:
        """Copy what has focus: a reply, an artifact, a log, or the highlighted sprite's name."""
        source = self.screen if hasattr(self.screen, "copy_text") else self.query_one(Dashboard)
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
        return self.query_one(Dashboard).target()

    def _agent(self) -> Pick | None:
        pick = self._pick()
        return pick if pick and pick.agent else None

    def _waiting(self) -> Pick | None:
        """The agent on screen, if its turn is over. A working agent gets steered instead."""
        p = self._agent()
        if p and p.agent.running:
            self.notify("It's still working. Steer it with t.", severity="warning")
            return None
        return p

    # Doing things

    def _ask(self, question: str, then, value: str = "") -> None:
        self.push_screen(Ask(question, value), lambda answer: answer and then(answer))

    @work(thread=True)
    def _act(self, done: str, fn, *args) -> None:
        ok, _ = self._call(fn, *args)
        if ok:
            self.call_from_thread(self.notify, done)
            self.call_from_thread(self.reload)

    def _tell(self, done: str, pick: Pick, text: str) -> None:
        """Send the agent a message: a new turn. A sleeping sprite wakes for it."""
        self._act(done, self.sprites.prompt, pick.box.id, pick.agent, text)

    def action_new_agent(self) -> None:
        """A new agent, with its own new sprite: repo, model, prompt."""
        def start(order: Order | None) -> None:
            if order:
                self.last = replace(self.last, model=order.model)
                self.notify("Creating a sprite for the agent, which takes a moment.")
                self._act("Agent started", self.sprites.start_agent, order)
        form = AgentForm("New agent", self.last, self.repos, self.settings.defaults_for)
        self.push_screen(form, start)

    def action_stop_agent(self) -> None:
        if p := self._agent():
            self._act("Agent stopped", self.sprites.interrupt, p.box.id, p.agent.id)

    def action_continue_agent(self) -> None:
        if p := self._waiting():
            self._tell("Agent continued", p, RESUME_PROMPT)

    def action_prompt(self) -> None:
        if p := self._agent():
            self.feedback(p)

    def action_approve(self) -> None:
        if p := self._waiting():
            self.approve(p)

    def action_deny(self) -> None:
        if p := self._waiting():
            self.deny(p)

    def feedback(self, p: Pick) -> None:
        self._ask("Feedback for the agent", lambda text: self._tell("Feedback sent", p, text))

    def approve(self, p: Pick) -> None:
        self._tell("Approved", p, APPROVE)

    def deny(self, p: Pick) -> None:
        self.push_screen(Ask("Why not? (optional, Enter to skip)"),
                         lambda reason: self._tell("Denied", p, f"{DENY} {reason or ''}".strip()))

    def action_steer(self) -> None:
        if p := self._agent():
            self._ask("Steer the running turn", lambda text: self._act(
                "Steer sent", self.sprites.steer, p.box.id, p.agent.id, text))

    @work(thread=True)
    def action_close_agent(self) -> None:
        """Destroy the agent's sprite, and with it anything not pushed."""
        pick = self.call_from_thread(self._pick)
        if not pick:
            return
        changed = []
        if pick.box.live:
            ok, items = self._call(self.sprites.artifacts, pick.box.id)
            changed = [a.title for a in items if a.kind == "diff"] if ok else []
        warning = f"\n\nUnpushed changes in: {', '.join(changed)}." if changed else ""
        question = (f"Destroy sprite {pick.box.name}? The agent and everything on the sprite "
                    f"are gone for good.{warning}")
        dialog = Confirm(question, "Destroy sprite")
        self.call_from_thread(self.push_screen, dialog, lambda yes: yes and self._close(pick))

    def _close(self, pick: Pick) -> None:
        self._act(f"Destroying {pick.box.name}", self.sprites.delete, pick.box.id)
        self.query_one(Dashboard).drop(pick.box.id)

    @work(thread=True)
    def action_shell(self) -> None:
        """The Console tab: `sprite console` on the agent's sprite, inside Wisp."""
        pick, view = self.call_from_thread(lambda: (self._pick(), self.query_one(Dashboard).panel()))
        if not pick:
            return
        if view.console():
            self.call_from_thread(view.show_shell)
            return
        console = Console(self.sprites.shell(pick.box.id), f"console {pick.box.name}")
        self.call_from_thread(view.attach, console)

    def action_serve(self) -> None:
        """Run the agent's project on its sprite, for UAT at the sprite's URL."""
        if not (pick := self._pick()):
            return
        labels = pick.box.labels
        command = labels.get("wisp/serve") or self.settings.serve_for(labels.get("wisp/repo", ""))
        if not command:
            self.notify("No serve command. Set serve in the config, for all repos or this one.",
                        severity="warning")
            return
        self._act("Serving on port 8080. o opens the sprite's URL.", self.sprites.serve,
                  pick.box.id, command)

    def action_evidence(self) -> None:
        """Record evidence on the agent's sprite: screenshots, videos, or reports."""
        if not (pick := self._pick()):
            return
        labels = pick.box.labels
        command = (labels.get("wisp/evidence")
                   or self.settings.evidence_for(labels.get("wisp/repo", "")))
        if not command:
            self.notify("No evidence command. Set evidence in the config, for all repos or "
                        "this one.", severity="warning")
            return
        self.notify("Recording evidence. Serve the project first (u) if it tests the app.")
        self._record_evidence(pick, command)

    @work(thread=True, group="evidence")
    def _record_evidence(self, pick: Pick, command: str) -> None:
        ok, code = self._call(self.sprites.evidence, pick.box.id, command)
        if not ok:
            return
        result = "Evidence recorded." if code == 0 else f"Evidence command exited {code}."
        self.call_from_thread(self.notify, f"{result} v lists it, l shows its output.",
                              severity="information" if code == 0 else "warning")
        self.call_from_thread(self._relist_artifacts, pick.box.id)

    def _relist_artifacts(self, box_id: str) -> None:
        for pane in self.query(f"#agent-{box_id} ArtifactsPane").results(ArtifactsPane):
            if pane.loaded:
                pane.action_refresh_list()

    @work(thread=True)
    def action_desktop(self) -> None:
        """Open the sprite's URL in the browser, for UAT of what the agent serves there."""
        pick = self.call_from_thread(self._pick)
        if not pick:
            return
        ok, url = self._call(self.sprites.desktop_url, pick.box.id)
        if ok and url:
            webbrowser.open(url)
        elif ok:
            self.call_from_thread(self.notify, "Nothing to open yet. Try again.")
