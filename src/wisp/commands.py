"""What the TUI does to an agent, from the shell.

Agents run in the cloud either way: these commands start nothing locally and
leave nothing running when they end. An agent is named by its sprite name or a
unique prefix of it.
"""

from dataclasses import replace
from datetime import UTC, datetime

from wisp.core import error_text
from wisp.dashboard import status
from wisp.logs import LOGS, save_logs
from wisp.view import Pick


def fleet(sprites) -> list[Pick]:
    """Every sprite with its agent, and the replies of each agent whose turn is over.
    Like Home, it never reads a sprite that isn't running."""
    picks = []
    for box in sprites.boxes():
        pick = Pick(box, sprites.agent_of(box))
        if pick.finished:
            pick = Pick(box, replace(pick.agent, results=tuple(sprites.results(box.id, box.id))))
        picks.append(pick)
    return picks


def find(picks: list[Pick], name: str) -> Pick:
    """The one agent this name means: the exact name first, then a unique prefix."""
    exact = [p for p in picks if name in (p.box.name, p.box.id)]
    found = exact or [p for p in picks if p.box.name.startswith(name)]
    if not found:
        raise ValueError(f"no agent matches {name}")
    if len(found) > 1:
        raise ValueError(f"{name} matches {', '.join(p.box.name for p in found)}")
    return found[0]


def line(pick: Pick, now: datetime) -> str:
    """`? needs you, cold  claude  wisp-bump-textual-3fa2  bump textual  tacoda/wisp`"""
    harness = (pick.agent.harness if pick.agent else None) or "-"
    task = pick.agent.preview if pick.agent else ""
    repo = pick.box.labels.get("wisp/repo", "")
    parts = [status(pick, now).plain.ljust(22), harness.ljust(8), pick.box.name, task, repo]
    return "  ".join(part for part in parts if part).rstrip()


def agents(sprites, args, io) -> int:
    now = datetime.now(UTC)
    rows = [line(pick, now) for pick in fleet(sprites)]
    print("\n".join(rows) or "No agents. Start one with wisp agent.", file=io.out)
    return 0


def text_of(args, io) -> str:
    return io.stdin.read().strip() if args.text == "-" else args.text


def prompt(sprites, args, io) -> int:
    pick = with_agent(find(fleet(sprites), args.agent))
    sprites.prompt(pick.box.id, pick.agent, text_of(args, io))  # a cold sprite starts for it
    print(f"Prompt sent to {pick.box.name}.", file=io.out)
    return 0


def steer(sprites, args, io) -> int:
    pick = working(find(fleet(sprites), args.agent))
    sprites.steer(pick.box.id, pick.agent.id, text_of(args, io))
    print(f"Steered {pick.box.name}.", file=io.out)
    return 0


def interrupt(sprites, args, io) -> int:
    pick = working(find(fleet(sprites), args.agent))
    sprites.interrupt(pick.box.id, pick.agent.id)
    print(f"Interrupted {pick.box.name}.", file=io.out)
    return 0


def results(sprites, args, io) -> int:
    pick = with_agent(find(fleet(sprites), args.agent))
    replies = [r.text for r in sprites.results(pick.box.id, pick.agent.id)]  # newest first
    shown = replies if args.all else replies[:1]
    print("\n\n---\n\n".join(shown) or "No results yet.", file=io.out)
    return 0


def destroy(sprites, args, io) -> int:
    pick = find(fleet(sprites), args.agent)
    if not (args.yes or confirmed(f"Destroy {pick.box.name} and its sprite for good?", io)):
        print(f"Kept {pick.box.name}.", file=io.err)
        return 1
    if pick.agent:
        save_logs(sprites, pick, LOGS)
    sprites.delete(pick.box.id)
    print(f"Destroyed {pick.box.name}. Its logs are in {LOGS / pick.box.name}", file=io.out)
    return 0


def confirmed(question: str, io) -> bool:
    print(f"{question} [y/N] ", end="", file=io.err, flush=True)
    return io.stdin.readline().strip().lower() in ("y", "yes")


def with_agent(pick: Pick) -> Pick:
    if not pick.agent:
        raise ValueError(f"{pick.box.name} has no agent")
    return pick


def working(pick: Pick) -> Pick:
    if not with_agent(pick).agent.running:
        raise ValueError(f"{pick.box.name} isn't working; send it a prompt instead")
    return pick


COMMANDS = {"agents": agents, "prompt": prompt, "steer": steer, "interrupt": interrupt,
            "results": results, "destroy": destroy}


def dispatch(args, sprites, io) -> int:
    """Run one command. Bad input exits 2; a failure from Sprites exits 1."""
    try:
        return COMMANDS[args.command](sprites, args, io)
    except ValueError as error:
        print(f"wisp: {error}", file=io.err)
        return 2
    except Exception as error:  # noqa: BLE001 - Sprites' message, not a traceback
        print(f"wisp: {error_text(error)}", file=io.err)
        return 1
