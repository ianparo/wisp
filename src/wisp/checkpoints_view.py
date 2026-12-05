"""Checkpoints: saved states of one agent's sprite.

`S` in an agent's view opens this list. `n` saves the sprite's state now, and
Enter restores the highlighted checkpoint after you confirm, which rolls the
sprite's disk back: files, repos, the agent's log, and Claude's session.
"""

from datetime import UTC, datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList

from wisp.core import Checkpoint
from wisp.dashboard import fill
from wisp.dialogs import Ask, Confirm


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


class CheckpointsScreen(Screen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back"),
                Binding("n", "save", "Save now"),
                Binding("g", "load", "Refresh")]

    def __init__(self, name: str):
        super().__init__()
        self.sprite = name
        self.items: list[Checkpoint] = []

    def compose(self) -> ComposeResult:
        yield Header()
        yield OptionList(id="checkpoint-list")
        yield Footer()

    def on_mount(self) -> None:
        panel = self.query_one(OptionList)
        panel.border_title = f"Checkpoints of {self.sprite} · Enter restores one · n saves now"
        panel.focus()
        self.action_load()

    @work(thread=True, group="checkpoints")
    def action_load(self) -> None:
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
            self.app.call_from_thread(self.action_load)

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
