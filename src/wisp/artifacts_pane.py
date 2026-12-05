"""The artifacts pane: what the agent made on its sprite, in a list with a viewer.

Artifacts are repo diffs, changed files, and recent images. A terminal can't
draw an image, so Enter on one downloads it and opens it on this machine. F5
lists again.
"""

import tempfile
import webbrowser
from pathlib import Path

from rich.syntax import Syntax
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import OptionList, RichLog
from textual.widgets.option_list import Option

from wisp.core import Agent, Artifact, Box, error_text
from wisp.sprites import Sprites

STYLES = (("###", "bold magenta"), ("diff --git", "bold"), ("+++", "bold"), ("---", "bold"),
          ("@@", "cyan"), ("+", "green"), ("-", "red"))
KIND_STYLE = {"diff": "magenta", "file": "", "image": "yellow", "conversation": "cyan",
              "commands": "cyan"}
IMAGE_NOTE = "Press Enter to open it on this machine, or s to save it to Downloads."


def diff_line(line: str) -> Text:
    style = next((style for start, style in STYLES if line.startswith(start)), "")
    return Text(line, style=style)


def label(artifact: Artifact) -> Text:
    kind = Text(f"{artifact.kind:<12}", KIND_STYLE.get(artifact.kind, ""))
    title = Text(artifact.title)
    title.no_wrap, title.overflow = True, "ellipsis"
    return kind + title


DOWNLOADS = Path("~/Downloads/wisp").expanduser()


def local_name(item: Artifact) -> str:
    """A diff saves as <repo>.diff; anything else keeps its file name. Never a path."""
    name = Path(item.title if item.kind == "diff" else item.ref).name or "artifact"
    return f"{name}.diff" if item.kind == "diff" else name


class ArtifactsPane(Horizontal):
    DEFAULT_CSS = """
    ArtifactsPane { height: 1fr; }
    ArtifactsPane OptionList { width: 45; border-right: solid $panel-lighten-2; }
    ArtifactsPane RichLog { width: 1fr; padding: 0 1; }
    """
    BINDINGS = [Binding("f5", "refresh_list", "Refresh artifacts"),
                Binding("s", "save", "Save to Downloads")]

    def __init__(self, box: Box | None, sprites: Sprites, agents: list[Agent], **kwargs):
        super().__init__(**kwargs)
        self.box, self.sprites, self.agents = box, sprites, agents
        self.items: list[Artifact] = []
        self.shown = ""  # the plain text of what the viewer shows, for copying
        self.loaded = False
        self.border_subtitle = "Enter opens an image · s saves to ~/Downloads/wisp · F5 refresh"

    def compose(self) -> ComposeResult:
        yield OptionList()
        yield RichLog(wrap=False)

    def retarget(self, box: Box | None, agents: list[Agent]) -> None:
        """Another agent's sprite: forget the last one's list and viewer."""
        self.agents = agents
        if (box.id if box else None) == (self.box.id if self.box else None):
            return
        self.box, self.items, self.shown, self.loaded = box, [], "", False
        self.query_one(OptionList).clear_options()
        self.query_one(RichLog).clear()

    def load(self) -> None:
        """List the artifacts the first time they're shown. F5 lists them again."""
        if self.box and not self.loaded:
            self.loaded = True
            self.action_refresh_list()

    def focus_list(self) -> None:
        self.query_one(OptionList).focus()

    @work(thread=True, exclusive=True, group="list")
    def action_refresh_list(self) -> None:
        box = self.box
        if not box:
            return
        try:
            found = self.sprites.artifacts(box.id)
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.app.call_from_thread(self.app.notify, error_text(error), severity="error")
            found = []
        if self.box is box:  # the cursor may have moved to another agent meanwhile
            self.app.call_from_thread(self.show_list, found)

    def show_list(self, items: list[Artifact]) -> None:
        self.items = items
        panel = self.query_one(OptionList)
        panel.clear_options()
        panel.add_options([Option(label(item)) for item in items])
        panel.highlighted = 0

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        event.stop()
        self.view(self.items[event.option_index])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        item = self.items[event.option_index]
        if item.kind == "image":
            self.open_image(item)

    @work(thread=True, exclusive=True, group="view")
    def view(self, item: Artifact) -> None:
        try:
            self.shown, lines = self.render_artifact(item)
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.shown, lines = "", [Text(f"Could not load it: {error}", "red")]
        self.app.call_from_thread(self.show, lines)

    def render_artifact(self, item: Artifact) -> tuple[str, list]:
        """The artifact's plain text (for copying) and what the viewer shows. In a worker."""
        loaders = {"diff": self._diff, "file": self._file}
        return loaders.get(item.kind, self._image)(item)

    def _diff(self, item: Artifact) -> tuple[str, list]:
        text = self.sprites.diff(self.box.id, item.ref)
        return text, [diff_line(line) for line in text.splitlines()]

    def _file(self, item: Artifact) -> tuple[str, list]:
        text = self.sprites.read_text(self.box.id, item.ref)
        return text, [Syntax(text, Syntax.guess_lexer(item.ref, text), line_numbers=True)]

    def _image(self, item: Artifact) -> tuple[str, list]:
        return item.ref, [Text(IMAGE_NOTE, "yellow")]

    def show(self, lines: list) -> None:
        viewer = self.query_one(RichLog)
        viewer.clear()
        for line in lines:
            viewer.write(line)

    def fetch(self, item: Artifact, folder: Path) -> Path:
        """Copy the artifact from the sprite into this folder. In a worker."""
        folder.mkdir(parents=True, exist_ok=True)
        local = folder / local_name(item)
        if item.kind == "diff":
            local.write_text(self.sprites.diff(self.box.id, item.ref))
        else:
            local.write_bytes(self.sprites.download(self.box.id, item.ref))
        return local

    def highlighted(self) -> Artifact | None:
        index = self.query_one(OptionList).highlighted
        return self.items[index] if index is not None and index < len(self.items) else None

    def action_save(self) -> None:
        if item := self.highlighted():
            self.save(item)

    @work(thread=True, group="save")
    def save(self, item: Artifact) -> None:
        try:
            local = self.fetch(item, DOWNLOADS)
            self.app.call_from_thread(self.app.notify, f"Saved {local}")
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.app.call_from_thread(self.app.notify, error_text(error), severity="error")

    @work(thread=True, group="open")
    def open_image(self, item: Artifact) -> None:
        try:
            local = self.fetch(item, Path(tempfile.gettempdir()) / "wisp")
            webbrowser.open(local.as_uri())
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.app.call_from_thread(self.app.notify, error_text(error), severity="error")
