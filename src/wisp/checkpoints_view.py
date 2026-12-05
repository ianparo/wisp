"""Checkpoints: saved states of one agent's sprite, as a tab in its panel.

`S` shows this tab. `n` saves the sprite's state now, and Enter restores the
highlighted checkpoint after you confirm, which rolls the sprite's disk back:
files, repos, the agent's log, and Claude's session.
"""

from datetime import UTC, datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import OptionList

from wisp.core import Checkpoint
from wisp.dialogs import Ask, Confirm
from wisp.view import fill


def age_text(created: datetime | None, now: datetime) -> str:
    if created is None:
        return ""
    minutes = int((now - created).total_seconds() // 60)
    if minutes < 60:
        return f"{minutes}m ago" if minutes else "just now"
    hours = minutes // 60
    return f"{hours}h ago" if hours < 48 else f"{hours // 24}d ago"


def checkpoint_row(checkpoint: Checkpoint, now: datetime) -> Text:
    """`◆ v3  before the refactor  2h ago`"""
    return Text.assemble(("◆ ", "green"), (checkpoint.id, "bold"),
                         f"  {checkpoint.comment}" if checkpoint.comment else "",
                         (f"  {age_text(checkpoint.created, now)}", "dim"))


class CheckpointsPane(Vertical):
    DEFAULT_CSS = "CheckpointsPane { height: 1fr; }"
    BINDINGS = [Binding("n", "save", "Save checkpoint"),
                Binding("f5", "refresh", "Refresh checkpoints")]

    def __init__(self, sprite: str):
        super().__init__()
        self.sprite = sprite
        self.items: list[Checkpoint] = []
        self.loaded = False
        self.border_subtitle = "Enter restores one · n saves now · F5 refresh"

    def compose(self) -> ComposeResult:
        yield OptionList(id="checkpoint-list")

    def load(self) -> None:
        """List the checkpoints the first time they're shown. F5 lists them again."""
        if not self.loaded:
            self.loaded = True
            self.action_refresh()

    @work(thread=True, group="checkpoints")
    def action_refresh(self) -> None:
        ok, found = self.app._call(self.app.sprites.checkpoints, self.sprite)
        if ok:
            self.app.call_from_thread(self.show, found)

    def show(self, found: list[Checkpoint]) -> None:
        self.items = found
        now = datetime.now(UTC)
        fill(self.query_one(OptionList), [checkpoint_row(c, now) for c in found],
             "No checkpoints yet. Press n to save one.", 0)

    def highlighted(self) -> Checkpoint | None:
        index = self.query_one(OptionList).highlighted
        return self.items[index] if index is not None and index < len(self.items) else None

    def action_save(self) -> None:
        self.app.push_screen(Ask("Save a checkpoint. A note for it (optional, Enter to skip):"),
                             lambda comment: self.save(comment or ""))

    @work(thread=True, group="checkpoints")
    def save(self, comment: str) -> None:
        ok, _ = self.app._call(self.app.sprites.save_checkpoint, self.sprite, comment)
        if ok:
            self.app.call_from_thread(self.notify, "Checkpoint saved.")
            self.app.call_from_thread(self.action_refresh)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if checkpoint := self.highlighted():
            question = (f"Restore {checkpoint.id}? The sprite's disk goes back to then: files, "
                        "repos, and the agent's conversation. Anything newer is lost.")
            self.app.push_screen(Confirm(question, "Restore"),
                                 lambda yes: yes and self.restore(checkpoint.id))

    @work(thread=True, group="checkpoints")
    def restore(self, checkpoint_id: str) -> None:
        ok, _ = self.app._call(self.app.sprites.restore_checkpoint, self.sprite, checkpoint_id)
        if ok:
            self.app.call_from_thread(self.notify, f"Restored {checkpoint_id}.")
            self.app.call_from_thread(self.app.reload)
