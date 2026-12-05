"""Small modal dialogs: a one-line question, yes or no, and one full text to read."""

from rich.markdown import Markdown
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Static


class Ask(ModalScreen[str | None]):
    """One-line question. Enter answers, Escape cancels."""

    BINDINGS = [Binding("escape", "dismiss", "Cancel")]

    def __init__(self, question: str, value: str = "", secret: bool = False):
        super().__init__()
        self.question = question
        self.value = value
        self.secret = secret  # a masked field, for values like API keys

    def compose(self) -> ComposeResult:
        with Vertical(id="ask"):
            yield Label(self.question)
            yield Input(value=self.value, password=self.secret)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss(event.value.strip() or None)


class Confirm(ModalScreen[bool]):
    """Yes or no. Cancel has focus, so a stray Enter changes nothing. y confirms."""

    BINDINGS = [Binding("y", "answer(True)", "Yes"), Binding("n", "answer(False)", "No"),
                Binding("escape", "answer(False)", "Cancel"),
                Binding("left,right", "app.focus_next", "Switch", show=False)]

    def __init__(self, question: str, yes: str):
        super().__init__()
        self.question, self.yes = question, yes

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm"):
            yield Label(self.question)
            with Horizontal(classes="buttons"):
                yield Button(self.yes, variant="error", id="yes")
                yield Button("Cancel", id="no")

    def on_mount(self) -> None:
        self.query_one("#no").focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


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
