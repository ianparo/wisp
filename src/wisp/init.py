"""`wisp init` writes a first config file from a few questions.

The file can hold your Claude token, so it is created readable by you alone (0600).
"""

import getpass
import json
import os
from collections.abc import Callable
from pathlib import Path

from wisp.local import fly_orgs

MORE = """
# More keys: setup, gh_user, public_url, [env], and [repo."owner/name"] tables.
# config.example.toml in the wisp repo explains each one.
"""


def quote(value: str) -> str:
    """A TOML basic string. JSON's escapes are a subset of TOML's."""
    return json.dumps(value)


def render(org: str, token: str, git: str, owners: list[str]) -> str:
    lines = [f"org = {quote(org)}"]
    if token:
        lines.append(f"claude_token = {quote(token)}")
    if git:
        lines.append(f"git = {quote(git)}")
    if owners:
        lines.append(f"repo_owners = [{', '.join(map(quote, owners))}]")
    return "\n".join(lines) + "\n" + MORE


def ask_org(ask: Callable[[str], str]) -> str:
    """The org, with your only Fly.io org as the default."""
    orgs = fly_orgs()
    default = next(iter(orgs)) if len(orgs) == 1 else ""
    if len(orgs) > 1:
        print("Your Fly.io orgs: " + ", ".join(orgs))
    org = ask(f"Fly.io org{f' [{default}]' if default else ''}: ").strip() or default
    if not org:
        raise ValueError("An org is required. `fly orgs list` shows yours.")
    return org


def init(path: Path, ask: Callable[[str], str] = input,
         ask_secret: Callable[[str], str] = getpass.getpass, force: bool = False) -> None:
    if path.exists() and not force:
        raise ValueError(f"{path} exists. Edit it, or run `wisp init --force` to start over.")
    org = ask_org(ask)
    token = ask_secret("Claude token from `claude setup-token` "
                       "(blank: use $CLAUDE_CODE_OAUTH_TOKEN): ").strip()
    git = ask("gitconfig profile for commits, e.g. ~/.gitconfig-you (blank: none): ").strip()
    owners = ask("GitHub owners for the repo list, comma-separated (blank: you): ")
    text = render(org, token, git, [o.strip() for o in owners.split(",") if o.strip()])
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)  # --force on an existing file keeps its old mode otherwise
    with os.fdopen(fd, "w") as file:
        file.write(text)
    print(f"Wrote {path}")
