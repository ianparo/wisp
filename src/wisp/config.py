"""Settings, read from ~/.config/wisp/config.toml. Every key is optional.

The file never holds a secret. `token_env` names the env var with the Sprites
token, and `claude_token_env` the one with your Claude subscription token (from
`claude setup-token`). `env` names more local env vars to pass to every agent.
`git` names a gitconfig profile file: its user.name and user.email go onto
every sprite. `setup` names a local script that prepares a new sprite for your
stack, `serve` is the command that runs the project for UAT, and `evidence` records
screenshots or reports. A `[repo."owner/name"]` table sets these for one repo; the agent form fills them in when you pick that repo.
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from wisp.core import GitIdentity
from wisp.local import gh_token, git_identity, list_repos
from wisp.sprites import TOKEN_VAR, Sprites

CONFIG_PATH = Path(os.getenv("WISP_CONFIG", "~/.config/wisp/config.toml")).expanduser()
KEYS = {"token_env", "claude_token_env", "env", "base_url", "git", "repo_owners", "gh_user",
        "setup", "serve", "evidence", "repo", "public_url"}
REPO_KEYS = {"setup", "serve", "evidence"}


@dataclass(frozen=True)
class Settings:
    token_env: str = "SPRITES_TOKEN"
    claude_token_env: str = TOKEN_VAR  # your subscription token, from `claude setup-token`
    env: tuple[str, ...] = ()  # more local env vars for every agent, like GH_TOKEN
    base_url: str | None = None
    git: str | None = None  # gitconfig profile file, e.g. ~/.gitconfig-tacoda
    repo_owners: tuple[str, ...] = ()  # gh owners for the repo list; yours when empty
    gh_user: str | None = None  # gh account for repos and the sprite; the active one when unset
    setup: str | None = None  # local script run on each new sprite, in the repo
    serve: str | None = None  # command that runs the project on port 8080, for UAT
    evidence: str | None = None  # command that writes screenshots and reports to $EVIDENCE_DIR
    per_repo: dict[str, dict[str, str]] = field(default_factory=dict)  # [repo."o/n"] tables
    public_url: bool = False  # each agent's sprite URL opens without a Sprites login

    def identity(self) -> GitIdentity | None:
        return git_identity(self.git) if self.git else None

    def repos(self) -> list[str]:
        return list_repos(self.repo_owners, self.gh_user)

    def setup_for(self, repo: str) -> str:
        """The repo's own setup script, else the default one, else none."""
        return self.per_repo.get(repo, {}).get("setup") or self.setup or ""

    def serve_for(self, repo: str) -> str:
        """The repo's own serve command, else the default one, else none."""
        return self.per_repo.get(repo, {}).get("serve") or self.serve or ""

    def evidence_for(self, repo: str) -> str:
        """The repo's own evidence command, else the default one, else none."""
        return self.per_repo.get(repo, {}).get("evidence") or self.evidence or ""

    def defaults_for(self, repo: str) -> tuple[str, str, str]:
        """What the agent form fills in for a repo: setup script, serve and evidence commands."""
        return self.setup_for(repo), self.serve_for(repo), self.evidence_for(repo)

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
        """Build the Sprites client. No network call happens here."""
        token = os.environ.get(self.token_env)
        if not token:
            raise ValueError(f"Set {self.token_env}. Create a token at https://sprites.dev")
        return Sprites.connect(token, self.base_url, self.agent_env(), self.identity(),
                               self.public_url)


def load(path: Path = CONFIG_PATH) -> Settings:
    if not path.exists():
        return Settings()
    raw = tomllib.loads(path.read_text())
    unknown = set(raw) - KEYS
    if unknown:
        raise ValueError(f"{path}: unknown keys {', '.join(sorted(unknown))}")
    per_repo = raw.pop("repo", {})
    for repo, table in per_repo.items():
        if unknown := set(table) - REPO_KEYS:
            raise ValueError(f"{path}: unknown keys for {repo}: {', '.join(sorted(unknown))}")
    tuples = {key: tuple(raw[key]) for key in ("repo_owners", "env") if key in raw}
    return Settings(**{**raw, **tuples}, per_repo=per_repo)
