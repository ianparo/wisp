"""Wisp's one seam with fly.io Sprites: one sprite per agent, Claude Code as a service.

Sprites has no agent API, so each turn is a sprite service that runs
`claude -p --output-format stream-json` and appends its output to a log on the
sprite. Wisp writes its own prompt and end-of-turn lines into the same log, so
one file holds the whole conversation. Everything here turns that log and the
SDK's models into Wisp's small types (Box, Agent, Line, Result).

A sprite that isn't `running` is never read, because any request wakes it.
What Wisp knows about a sleeping agent comes from the local ledger, and the
`wisp-` name prefix is how Wisp finds its own sprites.

Secrets never go into a service's env, which Sprites stores. Each turn gets a
private env file over exec, and the turn reads it and deletes it.
"""

import json
import re
import secrets
import shlex
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from sprites import ListOptions, SpritesClient, URLSettings

from wisp.core import Agent, Artifact, Box, Checkpoint, GitIdentity, Line, Order, Result
from wisp.inbox import STATE

DEFAULT_URL = "https://api.sprites.dev"
LABEL = "wisp"  # set on create, so the sprite says who made it
PREFIX = "wisp-"
HOME = "/home/sprite"  # the default sprite user's home
SERVICE = "wisp-agent"
APP = "wisp-app"  # the project, served for UAT
APP_PORT = 8080  # the port the sprite's URL reaches
SERVE_LOG = "~/.wisp/serve.log"
EVIDENCE_LOG = "~/.wisp/evidence.log"
EVIDENCE_TIMEOUT_SECONDS = 1800  # browser test suites run long
LOG = "~/.wisp/log.jsonl"  # the conversation: Wisp's lines and Claude's stream-json
RUN_LOG = "~/.wisp/run.log"  # setup output and Claude's stderr
LEDGER_PATH = STATE / "agents.json"
SETUP_TIMEOUT_SECONDS = 600
LOG_LINES = 2000
WORKING = {"starting", "running"}
TURN_BREAKS = {"wisp.end", "wisp.prompt"}
TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"

# Each turn, saved as ~/.wisp/turn.sh and run as a service. The prompt, model,
# token, and log line arrive in ~/.wisp/turn.env, so no user text is spliced into
# shell and no secret sits in the service's env. A service that exits gets
# restarted, and a cold wake restarts it too: with no turn.env left, it stops
# instead of repeating the turn. ANTHROPIC_API_KEY and ANTHROPIC_AUTH_TOKEN go
# first, because either one beats the subscription token. The held task keeps
# the sprite awake while Claude works.
TURN_SCRIPT = r"""cd ~
if [ ! -e ~/.wisp/turn.env ]; then sprite-env services stop wisp-agent; exit 0; fi
. ~/.wisp/turn.env
rm -f ~/.wisp/turn.env
printf '%s\n' "$WISP_LINE" >> ~/.wisp/log.jsonl
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN
sprite-env curl -X POST /v1/tasks -d "{\"name\": \"$WISP_TURN\", \"expire\": \"5m\"}" \
  >> ~/.wisp/run.log 2>&1
( while true; do sleep 60
  sprite-env curl -X PUT "/v1/tasks/$WISP_TURN" -d '{"expire": "5m"}' >/dev/null 2>&1; done ) &
heartbeat=$!
cd "$HOME/${WISP_DIR:-}" 2>/dev/null || cd ~
claude -p --output-format stream-json --verbose --dangerously-skip-permissions \
  ${WISP_CONTINUE:+--continue} ${WISP_MODEL:+--model "$WISP_MODEL"} "$WISP_PROMPT" \
  >> ~/.wisp/log.jsonl 2>> ~/.wisp/run.log
code=$?
printf '{"type": "wisp.end", "at": "%s", "exit": %s}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$code" \
  >> ~/.wisp/log.jsonl
kill "$heartbeat" 2>/dev/null
sprite-env curl -X DELETE "/v1/tasks/$WISP_TURN" >/dev/null 2>&1
sprite-env services stop wisp-agent >/dev/null 2>&1"""

# The bases for a diff: upstream, else origin/HEAD, else HEAD.
BASE = """for base in '@{u}' origin/HEAD HEAD; do git -C "$d" rev-parse -q --verify "$base" >/dev/null && break; done"""
# Every repo in REPOS that has changes: commits not upstream, status, and the full diff.
# Read-only: it never touches the index.
DIFF_SCRIPT = r"""for d in REPOS; do
  [ -d "$d.git" ] || continue
  BASE
  status=$(git -C "$d" status --short)
  ahead=$(git -C "$d" log --oneline "$base"..HEAD)
  [ -z "$status$ahead" ] && continue
  echo "### ${d%/} (against $(git -C "$d" rev-parse --abbrev-ref "$base"))"
  [ -n "$ahead" ] && echo "$ahead"
  [ -n "$status" ] && echo "$status"
  git -C "$d" --no-pager diff "$base"
done""".replace("BASE", BASE)
# Tab-separated `kind<TAB>path` lines: changed repos and their changed files, the
# evidence files, then images from the last day under ~ and /tmp.
LIST_SCRIPT = r"""for d in ~/*/; do
  [ -d "$d.git" ] || continue
  BASE
  [ -z "$(git -C "$d" status --porcelain)$(git -C "$d" log --oneline "$base"..HEAD)" ] && continue
  printf 'diff\t%s\n' "${d%/}"
  { git -C "$d" diff --name-only --diff-filter=d "$base"; git -C "$d" ls-files --others --exclude-standard; } |
    while read -r f; do printf 'file\t%s/%s\n' "${d%/}" "$f"; done
done
find ~ /tmp -maxdepth 4 -type f \( -iname '*.png' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.gif' \
  -o -iname '*.webp' \) -mmin -1440 -not -path '*/.git/*' -not -path '*/node_modules/*' -not -path '*/.wisp/*' 2>/dev/null |
  head -50 | while read -r f; do printf 'image\t%s\n' "$f"; done
find ~/.wisp/evidence -type f 2>/dev/null | sort | head -200 |
  while read -r f; do printf 'evidence\t%s\n' "$f"; done""".replace("BASE", BASE)
# Write private files from exec env, which Sprites doesn't keep: each WISP_FILE_N
# variable becomes the file at the Nth path, readable only by the sprite user.
WRITE_SCRIPT = 'umask 077; mkdir -p ~/.wisp; printf "%s" "$WISP_FILE_{n}" > {path}'
# The serve command runs in the repo with PORT set. A service comes back when the
# sprite wakes, so the sprite's URL wakes the app with it.
SERVE_SCRIPT = """cd "$HOME/{folder}" 2>/dev/null || cd ~
export PORT={port}
exec bash -c {command} >> ~/.wisp/serve.log 2>&1
"""
# The evidence command runs in the repo. It writes its screenshots, videos, and
# reports to EVIDENCE_DIR, and BASE_URL is the project `serve` runs on the sprite.
EVIDENCE_SCRIPT = """rm -rf ~/.wisp/evidence && mkdir -p ~/.wisp/evidence
cd "$HOME/{folder}" 2>/dev/null || cd ~
export EVIDENCE_DIR="$HOME/.wisp/evidence" BASE_URL="http://localhost:{port}" PORT={port}
bash -c {command} > ~/.wisp/evidence.log 2>&1
"""
HOME_PREFIX = re.compile(r"^/home/[^/]+/")
TOOL_ARGS = ("command", "file_path", "path", "pattern", "url", "query")


def sprite_name(prompt: str) -> str:
    """`wisp-fix-the-flaky-test-3fa2`: the first words of the task, made unique."""
    words = re.findall(r"[a-z0-9]+", prompt.lower())[:5]
    return "-".join(["wisp", *words])[:50] + f"-{secrets.token_hex(2)}"


# The ledger: what Wisp knows about each agent, kept on this machine.

def load_ledger(path: Path) -> dict[str, dict]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def save_ledger(path: Path, ledger: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=2))


def record_of(order: Order) -> dict:
    return {"task": order.prompt.splitlines()[0][:200], "repo": order.repo, "model": order.model,
            "serve": order.serve, "evidence": order.evidence}


def labels_of(record: dict) -> dict[str, str]:
    """The ledger record as the labels the screens read."""
    return {f"wisp/{key}": str(value) for key, value in record.items() if value}


# The log: one JSON object per line.

def parse_log(text: str) -> list[dict]:
    found = []
    for raw in text.splitlines():
        try:
            entry = json.loads(raw)
        except ValueError:
            continue  # a line cut short by a stop
        if isinstance(entry, dict):
            found.append(entry)
    return found


def tool_text(block: dict) -> str:
    """`Read /home/sprite/wisp` for one tool call: its name and its main argument."""
    given = block.get("input") or {}
    args = [str(given[name]) for name in TOOL_ARGS if name in given]
    return " · ".join([block.get("name") or "tool", *args])[:160]


def blocks_of(entry: dict) -> list[dict]:
    return (entry.get("message") or {}).get("content") or []


def reply_text(entry: dict) -> str:
    """What an assistant entry says, without its tool calls. "" for anything else."""
    if entry.get("type") != "assistant":
        return ""
    return "\n".join(b["text"] for b in blocks_of(entry) if b.get("type") == "text" and b.get("text"))


def assistant_line(entry: dict) -> Line | None:
    blocks = blocks_of(entry)
    text = reply_text(entry)
    tools = [f"⚙ {tool_text(b)}" for b in blocks if b.get("type") == "tool_use"]
    if not (text or tools):
        return None
    return Line("response" if text else "tool", "\n".join(filter(None, [text, *tools])))


def failed_result(entry: dict) -> Line | None:
    if not entry.get("is_error"):
        return None
    return Line("error", str(entry.get("result") or entry.get("subtype") or "failed"))


def failed_end(entry: dict) -> Line | None:
    return Line("error", f"Claude exited with {entry['exit']}") if entry.get("exit") else None


LINES = {"wisp.prompt": lambda entry: Line("prompt", entry.get("text", "")),
         "assistant": assistant_line, "result": failed_result, "wisp.end": failed_end}


def to_line(entry: dict) -> Line | None:
    """One log entry as a transcript line, or None for what the transcript skips."""
    handler = LINES.get(entry.get("type"))
    return handler(entry) if handler else None


def when(text: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def ended_at(entry: dict) -> datetime | None:
    return when(entry.get("at")) if entry.get("type") == "wisp.end" else None


def to_results(entries: list[dict]) -> list[Result]:
    """Every reply with text, newest first. A reply's time is when its turn ended."""
    found, turn = [], []
    for entry in entries:
        if text := reply_text(entry):
            turn.append(text)
        elif entry.get("type") in TURN_BREAKS and turn:
            found += [Result(text, ended_at(entry)) for text in turn]
            turn = []
    found += [Result(text) for text in turn]  # a turn still running
    return found[::-1]


def stream_error(messages) -> str:
    """The first error in a checkpoint or restore stream, or "" when it went through."""
    return next((str(m.error or m.data) for m in messages if m.error or m.type == "error"), "")


def env_file(env: dict[str, str]) -> str:
    """`export KEY='value'` lines for a turn to source."""
    return "".join(f"export {key}={shlex.quote(value)}\n" for key, value in env.items() if value)


def prompts_in(entries: list[dict]) -> int:
    return sum(1 for e in entries if e.get("type") == "wisp.prompt")


def prompt_entry(text: str) -> str:
    return json.dumps({"type": "wisp.prompt", "text": text, "at": datetime.now(UTC).isoformat()})


class Sprites:
    def __init__(self, client: SpritesClient, env: dict[str, str] | None = None,
                 identity: GitIdentity | None = None, ledger_path: Path = LEDGER_PATH,
                 public_url: bool = False):
        """`env` goes to every turn and to setup: the Claude token and any extras."""
        self.client = client
        self.env = env or {}
        self.identity = identity  # set on every sprite before an agent starts
        self.ledger_path = ledger_path
        self.public_url = public_url  # anyone with the link can open an agent's app, for UAT
        self.working: set[str] = set()  # sprites whose agent was working at the last look

    @classmethod
    def connect(cls, token: str, base_url: str | None, env: dict[str, str],
                identity: GitIdentity | None = None, public_url: bool = False) -> "Sprites":
        client = SpritesClient(token=token, base_url=base_url or DEFAULT_URL)
        return cls(client, env, identity, public_url=public_url)

    # Sprites

    def boxes(self) -> list[Box]:
        ledger = load_ledger(self.ledger_path)
        return [self._box(s, ledger.get(s.name, {})) for s in self._listed()]

    def _listed(self) -> list:
        """Every wisp sprite, with its status. (list_all_sprites leaves status empty.)"""
        found, token = [], None
        while True:
            page = self.client.list_sprites(
                ListOptions(prefix=PREFIX, max_results=100, continuation_token=token))
            found += page.sprites
            if not page.has_more:
                return found
            token = page.next_continuation_token

    @staticmethod
    def _box(s, record: dict) -> Box:
        details = (("sprite", s.name), ("status", s.status), ("region", s.primary_region),
                   ("url", s.url), ("created", s.created_at))
        return Box(id=s.name, name=s.name, state=s.status, live=s.status == "running",
                   details=details, labels=labels_of(record))

    def delete(self, name: str) -> None:
        self.client.destroy_sprite(name)
        ledger = load_ledger(self.ledger_path)
        if ledger.pop(name, None) is not None:
            save_ledger(self.ledger_path, ledger)

    def desktop_url(self, name: str) -> str | None:
        """The sprite's URL, where whatever the agent serves on port 8080 shows up."""
        return self.client.get_sprite(name).url

    @staticmethod
    def shell(name: str) -> list[str]:
        """A shell on the sprite, through the sprite CLI and its own login."""
        return ["sprite", "console", "-s", name]

    # Agents: Claude Code, one per sprite, one turn at a time

    def agent_of(self, box: Box) -> Agent:
        """The sprite's agent. Its log is read only while the sprite is up.

        Sprites sometimes reports a working sprite as cold for one look, mid-turn (seen
        live). So a sprite that was working at the last look stays working for one more.
        """
        labels = box.labels
        agent = Agent(box.id, "claude", labels.get("wisp/model") or None, running=False,
                      preview=labels.get("wisp/task", ""))
        if not box.live:
            # ponytail: one-look grace for a status blip; a real sleep shows on the next look.
            was_working = box.id in self.working
            self.working.discard(box.id)
            return replace(agent, running=was_working)
        entries = self._log(box.id)
        running = self._service_status(box.id) in WORKING
        (self.working.add if running else self.working.discard)(box.id)
        return replace(agent, running=running, prompts=prompts_in(entries))

    def events(self, name: str, agent_id: str | None = None) -> list[Line]:
        return [line for e in self._log(name) if (line := to_line(e))]

    def results(self, name: str, agent_id: str | None = None) -> list[Result]:
        return to_results(self._log(name))

    def run_log(self, name: str) -> str:
        """Setup output and Claude's stderr, newest last."""
        return self._read(name, RUN_LOG)

    def serve_log(self, name: str) -> str:
        """What the served project printed, newest last."""
        return self._read(name, SERVE_LOG)

    def evidence_log(self, name: str) -> str:
        """What the last evidence run printed."""
        return self._read(name, EVIDENCE_LOG)

    def evidence(self, name: str, command: str) -> int:
        """Run the evidence command in the repo, and return its exit code.

        Each run replaces the last run's evidence. A failing suite still leaves its
        screenshots and reports, so a nonzero exit code is a result, not an error.
        """
        script = EVIDENCE_SCRIPT.format(folder=self._repo_folder(name), port=APP_PORT,
                                        command=shlex.quote(command))
        result = self.client.sprite(name).run("bash", "-lc", script, capture_output=True,
                                              timeout=EVIDENCE_TIMEOUT_SECONDS, env=self.env)
        return result.returncode

    def _repo_folder(self, name: str) -> str:
        repo = load_ledger(self.ledger_path).get(name, {}).get("repo", "")
        return repo.split("/")[-1] if repo else ""

    def serve(self, name: str, command: str) -> None:
        """Run the project for UAT: the command, in the repo, as a service on port 8080.

        Serving again restarts it with the newest command.
        """
        script = SERVE_SCRIPT.format(folder=self._repo_folder(name), port=APP_PORT,
                                     command=shlex.quote(command))
        self._write(name, {"~/.wisp/serve.sh": script})
        sprite = self.client.sprite(name)
        if any(s.name == APP for s in sprite.list_services()):
            sprite.delete_service(APP)
        sprite.create_service(APP, "bash", ["-l", f"{HOME}/.wisp/serve.sh"], http_port=APP_PORT)
        sprite.start_service(APP)

    def start_agent(self, order: Order) -> tuple[str, str]:
        """A new agent with its own new sprite: this task, repo, and model.

        Creates the sprite, sets the git identity, clones the repo, runs the order's setup script there, and starts the first turn. Returns
        the sprite name twice: the agent and its sprite share it.
        """
        name = sprite_name(order.prompt)
        self.client.create_sprite(name, labels=[LABEL], wait_for_capacity=True)
        if self.public_url:
            self.client.update_url_settings(name, URLSettings(auth="public"))
        ledger = load_ledger(self.ledger_path)
        ledger[name] = record_of(order)
        save_ledger(self.ledger_path, ledger)
        if order.setup:
            self._write(name, {"~/.wisp/setup.sh": order.setup})
        if script := self._setup_script(order):
            self._setup(name, script)
        self._turn(name, order.task(), resume=False)
        return name, name

    def prompt(self, name: str, agent: Agent, text: str) -> None:
        """A new turn that continues the conversation."""
        self._turn(name, text, resume=True)

    def steer(self, name: str, agent_id: str, text: str) -> None:
        """Sprites can't add to a running turn, so stop it and start one with the steer."""
        self.interrupt(name, agent_id)
        self._turn(name, text, resume=True)

    def interrupt(self, name: str, agent_id: str | None = None) -> None:
        self.client.sprite(name).stop_service(SERVICE)

    def _turn(self, name: str, text: str, resume: bool) -> None:
        """Run one turn in the agent's repo, with the model the ledger recorded for it."""
        record = load_ledger(self.ledger_path).get(name, {})
        repo = record.get("repo", "")
        env = {**self.env, "WISP_TURN": secrets.token_hex(6), "WISP_PROMPT": text,
               "WISP_LINE": prompt_entry(text), "WISP_MODEL": record.get("model", ""),
               "WISP_DIR": repo.split("/")[-1] if repo else "",
               "WISP_CONTINUE": "1" if resume else ""}
        self._write(name, {"~/.wisp/turn.env": env_file(env), "~/.wisp/turn.sh": TURN_SCRIPT})
        sprite = self.client.sprite(name)
        if any(s.name == SERVICE for s in sprite.list_services()):
            sprite.delete_service(SERVICE)
        sprite.create_service(SERVICE, "bash", ["-l", f"{HOME}/.wisp/turn.sh"])
        if self._service_status(name) not in WORKING:
            sprite.start_service(SERVICE)

    def _service_status(self, name: str) -> str:
        services = self.client.sprite(name).list_services()
        found = next((s for s in services if s.name == SERVICE), None)
        return found.state.status if found and found.state else ""

    # Checkpoints: saved states of one agent's sprite

    def checkpoints(self, name: str) -> list[Checkpoint]:
        """Newest first. Sprites lists the live state as "Current"; it isn't a checkpoint."""
        found = [c for c in self.client.sprite(name).list_checkpoints() if c.id != "Current"]
        found = sorted(found, key=lambda c: c.create_time.timestamp() if c.create_time else 0,
                       reverse=True)
        return [Checkpoint(c.id, c.comment or "", c.create_time) for c in found]

    def save_checkpoint(self, name: str, comment: str = "") -> None:
        if error := stream_error(self.client.sprite(name).create_checkpoint(comment)):
            raise RuntimeError(f"Checkpoint failed: {error}")

    def restore_checkpoint(self, name: str, checkpoint_id: str) -> None:
        """Roll the sprite's disk back, the agent's log and Claude's session included."""
        if error := stream_error(self.client.sprite(name).restore_checkpoint(checkpoint_id)):
            raise RuntimeError(f"Restore failed: {error}")

    # Reading the sprite

    def artifacts(self, name: str) -> list[Artifact]:
        """Changed repos and files, evidence, and recent images, found by one shell call."""
        rows = [line.partition("\t")[::2] for line in self._bash(name, LIST_SCRIPT).splitlines()]
        images = {path for kind, path in rows if kind == "image"}
        return [Artifact(kind, HOME_PREFIX.sub("", path), path) for kind, path in rows
                if kind in ("diff", "file", "image", "evidence") and path
                and not (kind == "file" and path in images)]  # an image is listed once

    def diff(self, name: str, repo: str | None = None) -> str:
        """What the agent changed in one repo (or every repo under ~), as git shows it."""
        repos = shlex.quote(repo.rstrip("/") + "/") if repo else "~/*/"
        return self._bash(name, DIFF_SCRIPT.replace("REPOS", repos))

    def read_text(self, name: str, path: str) -> str:
        return self.download(name, path).decode(errors="replace")

    def download(self, name: str, path: str) -> bytes:
        result = self.client.sprite(name).run("cat", path, capture_output=True)
        if result.returncode != 0:
            raise RuntimeError(f"Can't read {path}: {(result.stderr or b'').decode()[-300:]}")
        return result.stdout or b""

    def _log(self, name: str) -> list[dict]:
        return parse_log(self._read(name, LOG))

    def _read(self, name: str, path: str) -> str:
        """The end of a file on the sprite, or "" when it doesn't exist yet."""
        script = f"tail -n {LOG_LINES} {path} 2>/dev/null || true"
        return self._bash(name, script)

    def _bash(self, name: str, script: str, what: str = "Command",
              env: dict[str, str] | None = None) -> str:
        result = self.client.sprite(name).run("bash", "-lc", script, capture_output=True,
                                              timeout=SETUP_TIMEOUT_SECONDS, env=env)
        if result.returncode != 0:
            raise RuntimeError(f"{what} failed: {(result.stderr or b'').decode()[-300:]}")
        return (result.stdout or b"").decode(errors="replace")

    def _write(self, name: str, files: dict[str, str]) -> None:
        """Private files on the sprite. Their contents travel in exec env, never in a command."""
        script = "; ".join(WRITE_SCRIPT.format(n=n, path=path) for n, path in enumerate(files))
        env = {f"WISP_FILE_{n}": text for n, text in enumerate(files.values())}
        self._bash(name, script, "Writing files", env)

    def _setup_script(self, order: Order) -> str:
        """Git credentials, the git identity, the clone, then the order's own setup.

        With a GH_TOKEN, `gh auth setup-git` makes git use it, so the clone and the agent's
        pushes work. Claude is already on the image.
        """
        steps = ["gh auth setup-git"] if "GH_TOKEN" in self.env else []
        steps += [prepared] if (prepared := order.prepare_command(self.identity)) else []
        where = order.folder if order.repo else "~"
        steps += [f"cd {where} && bash ~/.wisp/setup.sh"] if order.setup else []
        return " && ".join(steps)

    def _setup(self, name: str, script: str) -> None:
        """Run setup with its output kept in the run log; a failure shows its tail."""
        logged = f"mkdir -p ~/.wisp && {{ {script} ; }} >> {RUN_LOG} 2>&1 || " \
                 f"{{ tail -n 20 {RUN_LOG} >&2; exit 1; }}"
        self._bash(name, logged, "Setup", self.env)
