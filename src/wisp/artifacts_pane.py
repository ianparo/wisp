"""The artifacts pane: what the agent made on its sprite, in a list with a viewer.

Artifacts are repo diffs, changed files, evidence, and recent images. D downloads
the highlighted one to ~/Downloads/wisp/<sprite>/. A terminal can't draw an image
or play a video, so Enter on an image or evidence opens it on this machine. F5
lists again.
"""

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
KIND_STYLE = {"diff": "magenta", "file": "", "image": "yellow", "evidence": "green"}
IMAGE_NOTE = "Press Enter to open it on this machine, or D to download it."
TEXT_EVIDENCE = (".txt", ".log", ".json", ".md", ".xml", ".csv")  # shown in the viewer
DOWNLOADS = Path("~/Downloads/wisp").expanduser()


def local_path(sprite: str, item: Artifact) -> Path:
    """Where a download lands: the artifact's own path under the sprite's folder."""
    name = item.title.lstrip("/") + (".diff" if item.kind == "diff" else "")
    return DOWNLOADS / sprite / name


def diff_line(line: str) -> Text:
    style = next((style for start, style in STYLES if line.startswith(start)), "")
    return Text(line, style=style)


def label(artifact: Artifact) -> Text:
    kind = Text(f"{artifact.kind:<12}", KIND_STYLE.get(artifact.kind, ""))
    title = Text(artifact.title)
    title.no_wrap, title.overflow = True, "ellipsis"
    return kind + title


class ArtifactsPane(Horizontal):
    DEFAULT_CSS = """
    ArtifactsPane { height: 1fr; }
    ArtifactsPane OptionList { width: 45; border-right: solid $panel-lighten-2; }
    ArtifactsPane RichLog { width: 1fr; padding: 0 1; }
    """
    BINDINGS = [Binding("D", "download", "Download"),
                Binding("f5", "refresh_list", "Refresh artifacts")]

    def __init__(self, box: Box, sprites: Sprites, agents: list[Agent], **kwargs):
        super().__init__(**kwargs)
        self.box, self.sprites, self.agents = box, sprites, agents
        self.items: list[Artifact] = []
        self.shown = ""  # the plain text of what the viewer shows, for copying
        self.loaded = False
        self.border_subtitle = "D downloads · Enter opens an image · F5 refresh"

    def compose(self) -> ComposeResult:
        yield OptionList()
        yield RichLog(wrap=False)

    def load(self) -> None:
        """List the artifacts the first time they're shown. F5 lists them again."""
        if not self.loaded:
            self.loaded = True
            self.action_refresh_list()

    def focus_list(self) -> None:
        self.query_one(OptionList).focus()

    @work(thread=True, exclusive=True, group="list")
    def action_refresh_list(self) -> None:
        try:
            found = self.sprites.artifacts(self.box.id)
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.app.call_from_thread(self.app.notify, error_text(error), severity="error")
            found = []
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
        if item.kind in ("image", "evidence"):
            self.download(item, then_open=True)

    @work(thread=True, exclusive=True, group="view")
    def view(self, item: Artifact) -> None:
        try:
            self.shown, lines = self.render_artifact(item)
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.shown, lines = "", [Text(f"Could not load it: {error}", "red")]
        self.app.call_from_thread(self.show, lines)

    def render_artifact(self, item: Artifact) -> tuple[str, list]:
        """The artifact's plain text (for copying) and what the viewer shows. In a worker."""
        if item.kind == "evidence":
            return (self._file if item.ref.endswith(TEXT_EVIDENCE) else self._image)(item)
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

    def highlighted(self) -> Artifact | None:
        index = self.query_one(OptionList).highlighted
        return self.items[index] if index is not None and index < len(self.items) else None

    def action_download(self) -> None:
        if item := self.highlighted():
            self.download(item)

    @work(thread=True, group="open")
    def download(self, item: Artifact, then_open: bool = False) -> None:
        try:
            local = self.save(item)
        except Exception as error:  # noqa: BLE001 - shown, not raised
            self.app.call_from_thread(self.app.notify, error_text(error), severity="error")
            return
        if then_open:
            webbrowser.open(local.as_uri())
        else:
            self.app.call_from_thread(self.app.notify, f"Saved {local}")

    def save(self, item: Artifact) -> Path:
        """Download the artifact: a diff as git shows it, a file or an image as its bytes."""
        local = local_path(self.box.id, item)
        local.parent.mkdir(parents=True, exist_ok=True)
        if item.kind == "diff":
            local.write_text(self.sprites.diff(self.box.id, item.ref))
        else:
            local.write_bytes(self.sprites.download(self.box.id, item.ref))
        return local
