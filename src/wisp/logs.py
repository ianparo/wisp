"""An agent's logs, saved to a local folder rather than shown in the app.

`agent.log` is the whole session with what each tool returned; `sprite.log` is
the sprite's own side: setup output, Claude's stderr, and what serving printed.
Both are rewritten whole each time, from the sprite, so they survive the sprite
being destroyed.
"""

from pathlib import Path

from wisp.sprites import STATE
from wisp.view import Pick

LOGS = STATE / "logs"


def save_logs(sprites, pick: Pick, root: Path = LOGS) -> Path:
    """Write the agent's logs to <root>/<sprite name>/ and return that folder."""
    name = pick.box.id
    folder = root / (Path(pick.box.name).name or name)  # a name, never a path
    folder.mkdir(parents=True, exist_ok=True)
    session = [line.text for _, line in sprites.events(name, pick.agent.id, True)]
    (folder / "agent.log").write_text("".join(f"{text}\n" for text in session))
    (folder / "sprite.log").write_text(sprites.sprite_log(name))
    return folder
