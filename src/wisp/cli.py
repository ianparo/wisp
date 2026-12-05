"""`wisp` opens the TUI. The subcommands do the same work from the shell: start agents,
list them, prompt, steer, interrupt, read their results, and destroy them."""

import argparse
import asyncio
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import TextIO

from wisp.commands import dispatch
from wisp.config import CONFIG_PATH, Settings, load
from wisp.core import Order, error_text
from wisp.init import init
from wisp.orders import from_args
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
        epilog="Config: ~/.config/wisp/config.toml (set org). Wisp uses your Fly.io login, "
               "and the Claude token from claude_token in the config.")
    sub = root.add_subparsers(dest="command")
    i = sub.add_parser("init", help="write a first config file from a few questions")
    i.add_argument("--force", action="store_true", help="replace an existing config file")
    a = sub.add_parser("agent", help="start agents, each with its own sprite, without the TUI",
                       epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("prompt", nargs="?", help='the task, or "-" to read it from stdin')
    a.add_argument("--prompt-file", metavar="PATH", help="read the task from a file")
    a.add_argument("--repo", help="owner/name or GitHub URL, cloned to ~/name")
    a.add_argument("--model", help="Claude model (default: Claude's default)")
    a.add_argument("--orders", metavar="FILE.toml",
                   help="start an agent for every [[order]] in the file; flags become defaults")
    manage(sub)
    return root


def manage(sub) -> None:
    """The commands that act on running agents, named by sprite name or a unique prefix."""
    sub.add_parser("agents", help="list agents and what each is doing")
    for name, does in (("prompt", "send an agent a prompt (starts a cold sprite)"),
                       ("steer", "steer an agent's running turn")):
        p = sub.add_parser(name, help=does)
        p.add_argument("agent", help="sprite name, or a unique prefix")
        p.add_argument("text", help='what to say, or "-" to read it from stdin')
    sub.add_parser("interrupt", help="stop an agent's running turn").add_argument("agent")
    r = sub.add_parser("results", help="an agent's newest reply")
    r.add_argument("agent")
    r.add_argument("--all", action="store_true", help="every reply, newest first")
    d = sub.add_parser("destroy", help="destroy an agent and its sprite (logs are saved first)")
    d.add_argument("agent")
    d.add_argument("--yes", action="store_true", help="don't ask first")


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


def prepare(orders: list[Order], settings: Settings) -> list[Order]:
    """Each order with your tools' setup and its repo's setup command."""
    return [replace(order, tools=settings.setup, setup=settings.commands_for(order.repo).setup)
            for order in orders]


def start_agents(args, connect, io: Streams | None = None, settings: Settings | None = None) -> int:
    """Read and check every order, then run them in parallel."""
    io, settings = io or Streams(), settings or Settings()
    try:
        orders = prepare(from_args(args, io.stdin), settings)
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
    if args.command == "init":
        try:
            init(CONFIG_PATH, force=args.force)
        except (ValueError, OSError) as error:
            sys.exit(f"wisp: {error}")
        return
    try:
        settings = load()
    except (ValueError, OSError) as error:
        sys.exit(f"wisp: {error}")
    if args.command == "agent":
        sys.exit(start_agents(args, settings.connect, settings=settings))
    try:
        sprites = settings.connect()
    except Exception as error:  # noqa: BLE001 - a missing login or org, said plainly
        sys.exit(f"wisp: {error_text(error)}")
    if args.command:
        sys.exit(dispatch(args, sprites, Streams()))

    from wisp.app import Wisp

    run_tui(Wisp(sprites, settings))


def run_tui(app, exit_process=os._exit) -> None:
    """Run the app, then end the process without waiting on background threads.

    Wisp's threads only read from Sprites (a transcript follow reads every couple of
    seconds), so nothing is lost by not joining them. Waiting is what made quitting
    hang: asyncio.run joins its executor, then Python joins it again. The terminal is
    already restored when run_async returns.
    """
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(app.run_async())
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        exit_process(app.return_code or 0)
