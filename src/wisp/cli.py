"""`wisp` opens the TUI. `wisp agent` starts agents without it."""

import argparse
import asyncio
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TextIO

from wisp.config import load
from wisp.core import Order, error_text
from wisp.orders import from_args, with_defaults
from wisp.sprites import Sprites

MAX_PARALLEL = 8

EXAMPLES = """examples:
  wisp agent --repo tacoda/wisp --model opus "fix the test"
  gh issue view 42 | wisp agent --repo tacoda/wisp -
  wisp agent --orders sprint.toml
"""


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="wisp", description="One-key terminal UI for Claude Code agents on fly.io Sprites.",
        epilog="Config: ~/.config/wisp/config.toml (optional). "
               "The Sprites token comes from SPRITES_TOKEN, the Claude token "
               "from CLAUDE_CODE_OAUTH_TOKEN.")
    sub = root.add_subparsers(dest="command")
    a = sub.add_parser("agent", help="start agents, each with its own sprite, without the TUI",
                       epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("prompt", nargs="?", help='the task, or "-" to read it from stdin')
    a.add_argument("--prompt-file", metavar="PATH", help="read the task from a file")
    a.add_argument("--repo", help="owner/name or GitHub URL, cloned to ~/name")
    a.add_argument("--model", help="Claude model (default: Claude's default)")
    a.add_argument("--setup", metavar="SCRIPT",
                   help="script run in the repo on each new sprite (default: the config's, for the repo)")
    a.add_argument("--serve", metavar="COMMAND",
                   help="command that runs the project on $PORT 8080, for UAT (default: the config's)")
    a.add_argument("--evidence", metavar="COMMAND",
                   help="command that writes screenshots or reports to $EVIDENCE_DIR "
                        "(default: the config's)")
    a.add_argument("--orders", metavar="FILE.toml",
                   help="start an agent for every [[order]] in the file; flags become defaults")
    return root


def label(order: Order) -> str:
    return order.repo or order.prompt.splitlines()[0][:40]


def attempt(sprites: Sprites, order: Order) -> tuple[bool, str]:
    try:
        name, _ = sprites.start_agent(order)
        return True, f"ok    {name}  {label(order)}"
    except Exception as error:  # noqa: BLE001 - one failed order must not stop the others
        return False, f"FAIL  {label(order)}: {error_text(error)}"


@dataclass
class Streams:
    out: TextIO = field(default_factory=lambda: sys.stdout)
    err: TextIO = field(default_factory=lambda: sys.stderr)
    stdin: TextIO = field(default_factory=lambda: sys.stdin)


def start_agents(args, connect, io: Streams | None = None,
                 defaults=lambda repo: ("", "", "")) -> int:
    """Read and check every order, fill in the config's defaults, then run them in parallel."""
    io = io or Streams()
    try:
        orders = [with_defaults(order, defaults) for order in from_args(args, io.stdin)]
        sprites = connect()
    except (ValueError, OSError) as error:
        print(f"wisp: {error}", file=io.err)
        return 2
    print(f"Starting {len(orders)} agent(s)…", file=io.err)
    with ThreadPoolExecutor(max_workers=min(MAX_PARALLEL, len(orders))) as pool:
        results = list(pool.map(lambda order: attempt(sprites, order), orders))
    for _, line in results:
        print(line, file=io.out)
    return 0 if all(ok for ok, _ in results) else 1


def main(argv: list[str] | None = None) -> None:
    args = parser().parse_args(argv)
    try:
        settings = load()
    except (ValueError, OSError) as error:
        sys.exit(f"wisp: {error}")
    if args.command == "agent":
        sys.exit(start_agents(args, settings.connect, defaults=settings.defaults_for))
    try:
        sprites = settings.connect()
    except ValueError as error:
        sys.exit(f"wisp: {error}")

    from wisp.app import Wisp

    run_tui(Wisp(sprites, settings))


def run_tui(app, exit_process=os._exit) -> None:
    """Run the app, then end the process without waiting on background threads.

    Wisp's threads only read from Sprites (a stream waits up to a minute for its
    next frame), so nothing is lost by not joining them. Waiting is what made
    quitting hang: asyncio.run joins its executor, then Python joins it again.
    The terminal is already restored when run_async returns.
    """
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(app.run_async())
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        exit_process(app.return_code or 0)
