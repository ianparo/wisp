"""Wisp's own small types: a box (a sprite), its agent, and an order.

The Sprites module turns SDK models into these, so the app and the CLI never see
a vendor model.
"""

import re
import shlex
from dataclasses import dataclass, field
from datetime import datetime

# owner/name only: the value goes into a shell script.
REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def error_text(error: Exception) -> str:
    """What went wrong, short."""
    return str(error)[:300]


def parse_repo(text: str) -> str:
    """Accept `owner/name` or a GitHub URL. Raise ValueError otherwise."""
    repo = re.sub(r"^(https://)?github\.com/", "", text.strip()).removesuffix(".git")
    if not REPO.match(repo):
        raise ValueError(f"Repo must look like owner/name, not {text!r}")
    return repo


@dataclass(frozen=True)
class GitIdentity:
    """Who commits on a box: the user.name and user.email of a git profile."""

    name: str
    email: str

    def command(self) -> str:
        name, email = shlex.quote(self.name), shlex.quote(self.email)
        return f"git config --global user.name {name} && git config --global user.email {email}"


@dataclass(frozen=True)
class Box:
    id: str
    name: str
    state: str
    live: bool  # can run agents right now
    details: tuple[tuple[str, object], ...] = ()
    labels: dict[str, str] = field(default_factory=dict)  # what Wisp recorded about its agent


@dataclass(frozen=True)
class Result:
    """One reply an agent wrote: the text of a turn, and when."""

    text: str
    at: datetime | None = None


@dataclass(frozen=True)
class Agent:
    id: str
    harness: str | None
    model: str | None
    running: bool
    preview: str = ""
    prompts: int | None = None
    last_active: datetime | None = None
    results: tuple["Result", ...] = ()  # what it has written, newest first

    @property
    def reply(self) -> str:
        """What it said last."""
        return self.results[0].text if self.results else ""

    @property
    def asks(self) -> bool:
        """Its last reply ends in a question: it waits on an answer."""
        return self.reply.rstrip().endswith("?")


@dataclass(frozen=True)
class Line:
    kind: str  # prompt, steer, response, or info
    text: str


@dataclass(frozen=True)
class Artifact:
    """Something an agent made on a sprite: a repo diff, a file, an image, or a log."""

    kind: str  # diff, file, image, conversation, or commands
    title: str
    ref: str = ""  # a path for diff, file, and image; an agent id for conversation


@dataclass(frozen=True)
class Order:
    """Start an agent: this task, on this repo, with this model."""

    prompt: str
    model: str = ""
    repo: str = ""
    setup: str = ""  # a shell script, run in the repo before the agent starts
    serve: str = ""  # the command that runs the project on port 8080, for UAT
    evidence: str = ""  # the command that records screenshots, videos, or reports

    @property
    def folder(self) -> str:
        return "~/" + self.repo.split("/")[1]

    def clone_command(self) -> str:
        """Clone once. A second order on the same box reuses the folder."""
        url = f"https://github.com/{self.repo}.git"
        return (f"[ -d {self.folder} ] || gh repo clone {self.repo} {self.folder}"
                f" || git clone {url} {self.folder}")

    def prepare_command(self, identity: GitIdentity | None) -> str | None:
        """Shell setup before the agent starts: git identity, then the repo clone."""
        steps = [identity.command()] if identity else []
        steps += [self.clone_command()] if self.repo else []
        return " && ".join(steps) or None

    def task(self) -> str:
        if not self.repo:
            return self.prompt
        # The user's words come first, so previews show the task, not this note.
        return f"{self.prompt}\n\n(The repository {self.repo} is cloned at {self.folder}.)"


@dataclass(frozen=True)
class Checkpoint:
    """A saved state of an agent's sprite. Restoring one rolls its disk back to then."""

    id: str
    comment: str = ""
    created: datetime | None = None
