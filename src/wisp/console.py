"""A terminal inside the TUI: `sprite console` runs in a pseudo-terminal, `pyte` keeps its screen.

The widget forwards every key to the process except ctrl+], which hands focus
back to Wisp. The session keeps running when you leave it.
"""

import asyncio
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios
from functools import lru_cache

import pyte
from rich.style import Style
from rich.text import Text
from textual.message import Message
from textual.widget import Widget

LEAVE = "ctrl+right_square_bracket"
PASS_THROUGH = {"f2"}  # Wisp's next-pane key; never sent to the shell
KEYS = {
    "enter": b"\r", "tab": b"\t", "shift+tab": b"\x1b[Z", "backspace": b"\x7f",
    "escape": b"\x1b", "up": b"\x1b[A", "down": b"\x1b[B", "right": b"\x1b[C",
    "left": b"\x1b[D", "home": b"\x1b[H", "end": b"\x1b[F", "delete": b"\x1b[3~",
    "pageup": b"\x1b[5~", "pagedown": b"\x1b[6~",
}
HEX = set("0123456789abcdefABCDEF")


def ctrl_letter(key: str) -> str | None:
    """`a` for `ctrl+a`, None for anything else."""
    letter = key.removeprefix("ctrl+")
    is_letter = len(letter) == 1 and letter.isalpha()
    return letter.lower() if key.startswith("ctrl+") and is_letter else None


def key_bytes(key: str, character: str | None) -> bytes:
    """What a terminal sends for a Textual key."""
    if key in KEYS:
        return KEYS[key]
    if letter := ctrl_letter(key):
        return bytes([ord(letter) - 96])
    return character.encode() if character else b""


def color(name: str) -> str | None:
    """A pyte color name as a Rich color."""
    if name == "default":
        return None
    if len(name) == 6 and set(name) <= HEX:
        return f"#{name}"
    return {"brown": "yellow"}.get(name, name.replace("bright", "bright_"))


@lru_cache(maxsize=512)
def style(look: tuple) -> Style:
    """A Rich style for (fg, bg, bold, italics, underscore, reverse) of a pyte cell."""
    fg, bg, bold, italics, underscore, reverse = look
    return Style(color=color(fg), bgcolor=color(bg), bold=bold, italic=italics,
                 underline=underscore, reverse=reverse)


def render_screen(screen: pyte.Screen, show_cursor: bool) -> Text:
    lines = []
    for y in range(screen.lines):
        row, line = screen.buffer[y], Text()
        for x in range(screen.columns):
            c = row[x]
            look = style((c.fg, c.bg, c.bold, c.italics, c.underscore, c.reverse))
            if show_cursor and (x, y) == (screen.cursor.x, screen.cursor.y):
                look += Style(reverse=True)
            line.append(c.data, look)
        lines.append(line)
    return Text("\n").join(lines)


class Console(Widget, can_focus=True):
    DEFAULT_CSS = "Console { height: 1fr; border: round $accent; }"

    class Left(Message):
        """The user pressed ctrl+] to hand focus back to Wisp."""

    class Closed(Message):
        def __init__(self, console: "Console"):
            super().__init__()
            self.console = console

    def __init__(self, argv: list[str], title: str, **kwargs):
        super().__init__(**kwargs)
        self.argv = argv
        self.border_title = f"{title} · ctrl+] to leave"
        self.screen_ = pyte.Screen(80, 24)
        self.stream = pyte.ByteStream(self.screen_)
        self.process: subprocess.Popen | None = None
        self.fd: int | None = None

    def on_mount(self) -> None:
        self.fd, follower = pty.openpty()
        env = {**os.environ, "TERM": "xterm-256color"}
        # the shell only needs a tty on stdin; it puts it in raw mode and forwards every byte.
        self.process = subprocess.Popen(self.argv, stdin=follower, stdout=follower,
                                        stderr=follower, env=env, start_new_session=True)
        os.close(follower)
        asyncio.get_running_loop().add_reader(self.fd, self._read)

    def _read(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            data = b""
        if not data:
            self._stop_reading()
            self.post_message(self.Closed(self))
            return
        self.stream.feed(data)
        self.refresh()

    def _stop_reading(self) -> None:
        if self.fd is not None:
            asyncio.get_running_loop().remove_reader(self.fd)
            os.close(self.fd)
            self.fd = None

    def on_resize(self) -> None:
        columns, lines = max(self.content_size.width, 20), max(self.content_size.height, 5)
        self.screen_.resize(lines, columns)
        if self.fd is not None and self.process:
            winsize = struct.pack("HHHH", lines, columns, 0, 0)
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, winsize)
            self.process.send_signal(signal.SIGWINCH)  # the shell sends the new size on

    def on_key(self, event) -> None:
        if event.key in PASS_THROUGH:
            return
        event.stop()
        event.prevent_default()
        if event.key == LEAVE:
            self.post_message(self.Left())
            return
        data = key_bytes(event.key, event.character)
        if data and self.fd is not None:
            os.write(self.fd, data)

    def on_paste(self, event) -> None:
        if self.fd is not None:
            os.write(self.fd, event.text.encode())

    def render(self) -> Text:
        return render_screen(self.screen_, show_cursor=self.has_focus)

    def close(self) -> None:
        """End the session and its process."""
        self._stop_reading()
        if self.process and self.process.poll() is None:
            self.process.terminate()
