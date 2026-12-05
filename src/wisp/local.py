"""Things Wisp reads from your own machine: git profiles, gh repos, and your fly login."""

import json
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


def fly_token() -> str:
    """Your Fly.io login's token (`fly auth token`), or "" when you aren't logged in."""
    result = subprocess.run(["fly", "auth", "token"], capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def fly_orgs() -> dict[str, str]:
    """Your Fly.io orgs as {slug: name}, or {} when fly can't say."""
    result = subprocess.run(["fly", "orgs", "list", "--json"], capture_output=True, text=True,
                            check=False)
    try:
        return json.loads(result.stdout)
    except ValueError:
        return {}


def org_slug(org: str) -> str:
    """The Fly.io org's slug, given its slug or its name ("Dev Parento" -> "dev-parento")."""
    return next((slug for slug, name in fly_orgs().items() if org in (slug, name)), org)


def gh_token(gh_user: str | None) -> str:
    """The gh account's token (the active account without a user), or "" if gh has none."""
    command = ["gh", "auth", "token", *(["--user", gh_user] if gh_user else [])]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def gh_env(gh_user: str | None) -> dict[str, str]:
    """Env for gh. With a user, run as that account instead of the active one."""
    env = dict(os.environ)
    if gh_user:
        env["GH_TOKEN"] = gh_token(gh_user)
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
