"""Settings, read from ~/.config/wisp/config.toml. Every key is optional but `org`.

The file never holds a secret. Wisp signs in to Sprites with your Fly.io login
(`fly auth login`), in the organization `org` names. `claude_token_env` names the
env var with your Claude subscription token (from `claude setup-token`), and `env`
names more local env vars to pass to every agent. `git` names a gitconfig profile
file: its user.name and user.email go onto every sprite. `setup` installs your tools on
every new sprite, which is how a sprite gets them: Sprites has no base image. A
`[repo."owner/name"]` table holds that repo's own setup, serve, and port.
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from wisp.core import GitIdentity
from wisp.local import fly_token, gh_token, git_identity, list_repos, org_slug
from wisp.sprites import TOKEN_VAR, Account, Sprites

CONFIG_PATH = Path(os.getenv("WISP_CONFIG", "~/.config/wisp/config.toml")).expanduser()
KEYS = {"org", "claude_token_env", "env", "git", "repo_owners", "gh_user", "public_url", "setup",
        "repo"}
REPO_KEYS = {"setup", "serve", "port"}


@dataclass(frozen=True)
class RepoCommands:
    """One repo's own commands, from its codebase: usually make targets or scripts."""

    setup: str = ""  # runs in the clone before the agent starts; a failure stops the start
    serve: str = ""  # runs the project for UAT
    port: int | None = None  # where serve listens

    @property
    def servable(self) -> bool:
        return bool(self.serve and self.port)


@dataclass(frozen=True)
class Settings:
    org: str = ""  # the Fly.io organization that owns your sprites: its slug or its name
    claude_token_env: str = TOKEN_VAR  # your subscription token, from `claude setup-token`
    env: tuple[str, ...] = ()  # more local env vars for every agent, like GH_TOKEN
    git: str | None = None  # gitconfig profile file, e.g. ~/.gitconfig-tacoda
    repo_owners: tuple[str, ...] = ()  # gh owners for the repo list; yours when empty
    gh_user: str | None = None  # gh account for repos and the sprite; the active one when unset
    public_url: bool = False  # each agent's sprite URL opens without a Sprites login
    setup: str = ""  # runs in ~ on every new sprite, before the clone: installs your tools
    repo: dict[str, RepoCommands] = field(default_factory=dict)  # owner/name -> its commands

    def commands_for(self, repo: str) -> RepoCommands:
        return self.repo.get(repo, RepoCommands())

    def identity(self) -> GitIdentity | None:
        return git_identity(self.git) if self.git else None

    def repos(self) -> list[str]:
        return list_repos(self.repo_owners, self.gh_user)

    def agent_env(self) -> dict[str, str]:
        """What every agent gets: each name in `env` that is set, a GitHub token, and the
        Claude token. The GitHub token is GH_TOKEN from `env`, else the gh account's own."""
        claude = os.environ.get(self.claude_token_env)
        if not claude:
            raise ValueError(f"Set {self.claude_token_env} to your Claude subscription token. "
                             "Run `claude setup-token` to make one.")
        extra = {name: os.environ[name] for name in self.env if os.environ.get(name)}
        if "GH_TOKEN" not in extra and (github := gh_token(self.gh_user)):
            extra["GH_TOKEN"] = github
        return {**extra, TOKEN_VAR: claude}

    def connect(self) -> Sprites:
        """Sign in to Sprites with your Fly.io login, in your org."""
        if not self.org:
            raise ValueError('Set org = "<slug>" in the config: the Fly.io organization that '
                             "owns your sprites. `fly orgs list` shows the slugs.")
        token = fly_token()
        if not token:
            raise ValueError("Log in to Fly.io first: fly auth login")
        account = Account(org_slug(self.org), self.public_url)
        return Sprites.connect(account, token, self.agent_env(), self.identity())


def load(path: Path = CONFIG_PATH) -> Settings:
    if not path.exists():
        return Settings()
    raw = tomllib.loads(path.read_text())
    unknown = set(raw) - KEYS
    if unknown:
        raise ValueError(f"{path}: unknown keys {', '.join(sorted(unknown))}")
    tuples = {key: tuple(raw[key]) for key in ("repo_owners", "env") if key in raw}
    return Settings(**{**raw, **tuples, "repo": repo_commands(path, raw.get("repo", {}))})


def repo_commands(path: Path, tables: dict) -> dict[str, RepoCommands]:
    """`[repo."owner/name"]` tables: setup, serve, and port."""
    for name, table in tables.items():
        unknown = set(table) - REPO_KEYS
        if unknown:
            raise ValueError(f"{path}: repo {name}: unknown keys {', '.join(sorted(unknown))}")
    return {name: RepoCommands(**table) for name, table in tables.items()}
