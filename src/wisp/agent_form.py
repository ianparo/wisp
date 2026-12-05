"""The agent form: repo, model, prompt, setup script, serve and evidence commands.

Picking a repo fills in that repo's setup script and commands from the config.
"""

from collections.abc import Callable
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Select

from wisp.core import Order, parse_repo


class AgentForm(ModalScreen[Order | None]):
    """Enter in any field starts the agent. Tab moves on. Escape cancels."""

    BINDINGS = [Binding("escape", "dismiss", "Cancel")]

    def __init__(self, title: str, last: Order, repos: list[str],
                 defaults: Callable[[str], tuple[str, str, str]] = lambda repo: ("", "", "")):
        super().__init__()
        self.title_text = title
        self.last = last  # remembers the model you chose before
        self.repos = repos  # owner/name, from gh
        self.defaults = defaults  # repo -> (setup script path, serve, evidence), from the config

    def compose(self) -> ComposeResult:
        with Vertical(id="agent-form"):
            yield Label(self.title_text, id="title")
            yield self._repo_field()
            yield Input(self.last.model, placeholder="model (blank: Claude's default)", id="model")
            yield Input(placeholder="prompt: what should the agent do?", id="prompt")
            setup, serve, evidence = self.defaults("")
            yield Input(setup, placeholder="setup script: local path, run in the repo (optional)",
                        id="setup")
            yield Input(serve, placeholder="serve command: runs the project on $PORT 8080 (optional)",
                        id="serve")
            yield Input(evidence, placeholder="evidence command: writes to $EVIDENCE_DIR (optional)",
                        id="evidence")
            yield Label("Enter starts the agent · Tab next field · Esc cancels", classes="hint")

    def _repo_field(self):
        """A gh repo list when there is one (type to jump), else free text."""
        if not self.repos:
            return Input(placeholder="repo: owner/name (optional)", id="repo")
        options = [(f"{repo.split('/')[1]} · {repo.split('/')[0]}", repo) for repo in self.repos]
        return Select(options, prompt="repo (none)", id="repo")

    def _repo(self) -> str:
        field = self.query_one("#repo")
        if isinstance(field, Select):
            return "" if field.value is Select.NULL else field.value
        return parse_repo(field.value) if field.value.strip() else ""

    def on_mount(self) -> None:
        self.query_one("#repo").focus()

    def _text(self, field: str) -> str:
        return self.query_one(f"#{field}", Input).value.strip()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        prompt = self._text("prompt")
        if not prompt:
            self.notify("Write a prompt first.", severity="warning")
            self.query_one("#prompt").focus()
            return
        try:
            repo, setup = self._repo(), self._setup()
        except (ValueError, OSError) as error:
            self.notify(str(error), severity="error")
            return
        self.dismiss(Order(prompt=prompt, model=self._text("model"), repo=repo, setup=setup,
                           serve=self._text("serve"), evidence=self._text("evidence")))

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "repo":
            self._fill(self._repo())

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "repo":
            try:
                self._fill(parse_repo(event.value))
            except ValueError:
                pass  # not a whole owner/name yet

    def _fill(self, repo: str) -> None:
        """The chosen repo's setup script and commands."""
        for field, value in zip(("setup", "serve", "evidence"), self.defaults(repo), strict=True):
            self.query_one(f"#{field}", Input).value = value

    def _setup(self) -> str:
        """The setup script's text, read now, so a bad path shows here instead of later."""
        path = self._text("setup")
        return Path(path).expanduser().read_text() if path else ""
