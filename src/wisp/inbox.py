"""The inbox: everything that needs you, oldest first.

An item leaves by itself when its cause clears, or when you dismiss it. Each
item's key names the exact thing it is about (this turn, this issue), so a dismissal never hides the next one.
"""

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from wisp.view import Pick

STATE = Path(os.getenv("XDG_STATE_HOME", "~/.local/state")).expanduser() / "wisp"
DISMISSED_PATH = STATE / "inbox.json"
OLDEST = datetime.min.replace(tzinfo=None)


@dataclass(frozen=True)
class Item:
    key: str
    kind: str  # asks, waiting, error
    text: str
    box_id: str | None = None  # the agent's sprite, when the item is about one
    at: datetime | None = None


def turn_item(pick: Pick) -> Item | None:
    """An agent whose turn is over waits on you, whether or not it asked."""
    agent = pick.agent
    if not agent or agent.running:
        return None
    newest = max((r.at for r in agent.results if r.at), default=None)
    turn = newest.isoformat() if newest else str(agent.prompts)
    kind = "asks" if agent.asks else "waiting"
    text = agent.reply.strip().splitlines()[-1] if agent.reply.strip() else agent.preview
    return Item(f"turn:{pick.box.id}:{agent.id}:{turn}", kind, text, pick.box.id, newest)


def issue_item(pick: Pick) -> Item | None:
    issue = pick.box.issue
    return Item(f"issue:{pick.box.id}:{issue}", "error", issue, pick.box.id) if issue else None


def all_items(fleet) -> list[Item]:
    found = [item for pick in fleet for item in (turn_item(pick), issue_item(pick)) if item]
    return sorted(found, key=lambda i: i.at.replace(tzinfo=None) if i.at else OLDEST)


def inbox_items(fleet: list[Pick], dismissed=frozenset()) -> list[Item]:
    return [item for item in all_items(fleet) if item.key not in dismissed]


def load_dismissed(path: Path = DISMISSED_PATH) -> set[str]:
    try:
        return set(json.loads(path.read_text()))
    except (OSError, ValueError, TypeError):
        return set()


def save_dismissed(path: Path, dismissed: set[str], keep: set[str]) -> None:
    """Write the dismissals that still matter: items that are gone need no memory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(dismissed & keep)))
