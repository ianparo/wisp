"""The message bar: one line at the bottom of the dashboard to talk to an agent.

It follows the highlighted agent. Enter sends a message, or steers the agent if
it is mid-turn. F8 interrupts it, and escape goes back to the lists.
"""

from rich.markdown import Markdown
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Static

from wisp.core import error_text
from wisp.sprites import Sprites
from wisp.view import Pick

NO_AGENT = "highlight an agent to message it"


class MessageBar(Horizontal):
    DEFAULT_CSS = """
    MessageBar { height: 3; border-top: solid $panel-lighten-2; }
    MessageBar Label { padding: 1 1 0 1; color: $text-muted; }
    MessageBar Input { width: 1fr; }
    """
    BINDINGS = [Binding("f8", "interrupt", "Interrupt agent")]

    def __init__(self, sprites: Sprites, **kwargs):
        super().__init__(**kwargs)
        self.sprites = sprites
        self.pick: Pick | None = None  # the app swaps in a fresh pick on every refresh

    def compose(self) -> ComposeResult:
        yield Label("to: nobody")
        yield Input(placeholder=NO_AGENT)

    def set_target(self, pick: Pick | None) -> None:
        self.pick = pick
        to = f"to: {pick.agent.harness or 'agent'} · {pick.box.name}" if pick else "to: nobody"
        self.query_one(Label).update(to)
        verb = "steer it" if pick and pick.agent.running else "message it"
        self.query_one(Input).placeholder = f"Enter to {verb}" if pick else NO_AGENT

    def focus_input(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        text, event.input.value = event.value.strip(), ""
        if not (text and self.pick):
            return
        box, agent = self.pick.box.id, self.pick.agent
        if agent.running:
            self.send("Steer sent", self.sprites.steer, box, agent.id, text)
        else:
            self.send("Message sent", self.sprites.prompt, box, agent, text)

    def action_interrupt(self) -> None:
        if self.pick:
            self.send("Interrupted", self.sprites.interrupt, self.pick.box.id, self.pick.agent.id)

    @work(thread=True, group="send")
    def send(self, done: str, fn, *args) -> None:
        try:
            fn(*args)
            self.app.call_from_thread(self.app.notify, done)
        except Exception as error:  # noqa: BLE001 - every API failure goes to the user
            self.app.call_from_thread(self.app.notify, error_text(error), severity="error")


class ResultScreen(ModalScreen[None]):
    """One full reply, as Markdown. C copies it, escape closes it."""

    BINDINGS = [Binding("escape", "dismiss", "Close"), Binding("C", "app.copy", "Copy")]

    def __init__(self, title: str, text: str):
        super().__init__()
        self.title_text, self.text = title, text

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="result"):
            yield Static(Markdown(self.text))

    def on_mount(self) -> None:
        self.query_one("#result").border_title = self.title_text
        self.query_one("#result").border_subtitle = "C copy · esc close"

    def copy_text(self) -> str:
        return self.text
