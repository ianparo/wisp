"""Things Wisp reads from your own machine: git profiles and gh repos."""

import os
import subprocess
from pathlib import Path

from wisp.core import GitIdentity

REPO_LIMIT = "500"


def git_value(profile: str, key: str) -> str:
    """One value from a gitconfig file, or "" when it is not set."""
    path = str(Path(profile).expanduser())
    result = subprocess.run(["git", "config", "-f", path, "--get", key],
                            capture_output=True, text=True, check=False)  # unset key exits 1
    return result.stdout.strip()


def git_identity(profile: str) -> GitIdentity:
    name, email = git_value(profile, "user.name"), git_value(profile, "user.email")
    if not (name and email):
        raise ValueError(f"{profile}: needs user.name and user.email")
    return GitIdentity(name=name, email=email)


def gh_env(gh_user: str | None) -> dict[str, str]:
    """Env for gh. With a user, run as that account instead of the active one."""
    env = dict(os.environ)
    if gh_user:
        token = subprocess.run(["gh", "auth", "token", "--user", gh_user],
                               capture_output=True, text=True, check=True)
        env["GH_TOKEN"] = token.stdout.strip()
    return env


def list_repos(owners: tuple[str, ...], gh_user: str | None) -> list[str]:
    """`owner/name` for every repo gh can see under each owner (yours if none)."""
    env = gh_env(gh_user)
    found: set[str] = set()
    for owner in owners or ("",):
        command = ["gh", "repo", "list", *([owner] if owner else []), "--limit", REPO_LIMIT,
                   "--json", "nameWithOwner", "-q", ".[].nameWithOwner"]
        result = subprocess.run(command, capture_output=True, text=True, env=env, check=True)
        found.update(result.stdout.split())
    return sorted(found)
