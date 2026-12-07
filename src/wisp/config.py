"""Settings, read from ~/.config/wisp/config.toml. Every key is optional but `org`.

Wisp signs in to Sprites with your Fly.io login (`fly auth login`), in the
organization `org` names. Your Claude subscription token (from `claude setup-token`)
comes from the CLAUDE_CODE_OAUTH_TOKEN env var. The `[env]` table holds more env vars to
pass to every agent, so a file with one must be readable by you alone (chmod 600). `git` names a gitconfig profile
file: its user.name and user.email go onto every sprite. `setup` names a shell script
that installs your tools on every new sprite, which is how a sprite gets them: Sprites
has no base image. A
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
KEYS = {"org", "env", "git", "repo_owners", "gh_user", "public_url", "setup",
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
    env: dict[str, str] = field(default_factory=dict)  # more env vars for every agent
    git: str | None = None  # gitconfig profile file, e.g. ~/.gitconfig-tacoda
    repo_owners: tuple[str, ...] = ()  # gh owners for the repo list; yours when empty
    gh_user: str | None = None  # gh account for repos and the sprite; the active one when unset
    public_url: bool = False  # each agent's sprite URL opens without a Sprites login
    setup: str = ""  # the setup script's text: runs in ~ on every new sprite, before the clone
    repo: dict[str, RepoCommands] = field(default_factory=dict)  # owner/name -> its commands

    def commands_for(self, repo: str) -> RepoCommands:
        return self.repo.get(repo, RepoCommands())

    def identity(self) -> GitIdentity | None:
        return git_identity(self.git) if self.git else None

    def repos(self) -> list[str]:
        return list_repos(self.repo_owners, self.gh_user)

    def agent_env(self) -> dict[str, str]:
        """What every agent gets: the `env` table, a GitHub token, and the Claude token.
        The GitHub token is GH_TOKEN from `env`, else the gh account's own. The Claude token
        comes from the CLAUDE_CODE_OAUTH_TOKEN env var."""
        claude = os.environ.get(TOKEN_VAR)
        if not claude:
            raise ValueError(f"Export {TOKEN_VAR} with your Claude subscription token. "
                             "Run `claude setup-token` to make one.")
        extra = {name: value for name, value in self.env.items() if value}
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
    check_private(path, raw)
    if isinstance(raw.get("env"), list):  # names of shell env vars, as Harbor takes them
        raw["env"] = {name: os.environ.get(name, "") for name in raw["env"]}
    tuples = {key: tuple(raw[key]) for key in ("repo_owners",) if key in raw}
    if "setup" in raw:
        raw["setup"] = setup_script(path.parent / Path(raw["setup"]).expanduser())
    return Settings(**{**raw, **tuples, "repo": repo_commands(path, raw.get("repo", {}))})


def setup_script(path: Path) -> str:
    """The text of the script `setup` names, as Harbor reads its base.sh.
    A relative path is relative to the config file."""
    try:
        return path.read_text()
    except OSError as e:
        raise ValueError(f"Can't read the setup script {path}: {e.strerror}") from e


def check_private(path: Path, raw: dict) -> None:
    """A file with secrets in it must be readable by its owner alone, like an ssh key.
    An `env` list only names shell env vars, so it holds no secret; an `[env]` table does."""
    if isinstance(raw.get("env"), dict) and path.stat().st_mode & 0o077:
        raise ValueError(f"{path} holds secrets, so only you may read it: chmod 600 {path}")


def repo_commands(path: Path, tables: dict) -> dict[str, RepoCommands]:
    """`[repo."owner/name"]` tables: setup, serve, and port."""
    for name, table in tables.items():
        unknown = set(table) - REPO_KEYS
        if unknown:
            raise ValueError(f"{path}: repo {name}: unknown keys {', '.join(sorted(unknown))}")
    return {name: RepoCommands(**table) for name, table in tables.items()}
