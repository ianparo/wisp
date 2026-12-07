"""Wisp's one seam with fly.io Sprites: one sprite per agent, Claude Code as a service.

Sprites has no agent API, so each turn is a sprite service that runs
`claude -p --output-format stream-json` and appends its output to a log on the
sprite. Wisp writes its own prompt and end-of-turn lines into the same log, so
one file holds the whole conversation. Everything here turns that log and the
SDK's models into Wisp's small types (Box, Agent, Line, Result).

A sprite that isn't `running` is never read, because any request starts it.
What Wisp knows about a cold agent comes from the local ledger, and the `wisp-`
name prefix is how Wisp finds its own sprites.

Secrets never go into a service's env, which Sprites stores. Each turn gets a
private env file over exec, and the turn reads it and deletes it.
"""

import gzip
import json
import os
import re
import secrets
import shlex
import threading
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from sprites import ListOptions, SpritesClient, URLSettings
from sprites.exceptions import NetworkError

from wisp.core import Agent, Artifact, Box, GitIdentity, Line, Order, Result

STATE = Path(os.getenv("XDG_STATE_HOME", "~/.local/state")).expanduser() / "wisp"
LABEL = "wisp"  # set on create, so the sprite says who made it
PREFIX = "wisp-"
HOME = "/home/sprite"  # the default sprite user's home
SERVICE = "wisp-agent"
APP = "wisp-app"  # the project, served for UAT
LOG = "~/.wisp/log.jsonl"  # the conversation: Wisp's lines and Claude's stream-json
RUN_LOG = "~/.wisp/run.log"  # setup output and Claude's stderr
SERVE_LOG = "~/.wisp/serve.log"
LEDGER_PATH = STATE / "agents.json"
SETUP_TIMEOUT_SECONDS = 600
LOG_LINES = 5000
FOLLOW_SECONDS = 2.0  # how often a running turn's log is read again
WORKING = {"starting", "running"}
TURN_BREAKS = {"wisp.end", "wisp.prompt"}
TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"
TOOL_ARGS = ("skill", "subagent_type", "description", "command", "file_path", "path", "pattern",
             "url", "query")
RESULT_LINES = 12  # tool output lines kept in agent.log, per tool call
RESULT_WIDTH = 200

# Each turn, saved as ~/.wisp/turn.sh and run as a service. The prompt, model,
# token, and log line arrive in ~/.wisp/turn.env, so no user text is spliced into
# shell and no secret sits in the service's env. A service that exits gets
# restarted, and a cold start restarts it too: with no turn.env left, it stops
# instead of repeating the turn. ANTHROPIC_API_KEY and ANTHROPIC_AUTH_TOKEN go
# first, because either one beats the subscription token. The held task keeps
# the sprite running while Claude works.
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
# Tab-separated `kind<TAB>path` lines: changed repos and their changed files, then
# images from the last day under ~ and /tmp.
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
  head -50 | while read -r f; do printf 'image\t%s\n' "$f"; done""".replace("BASE", BASE)
# Write private files from exec env, which Sprites doesn't keep: each WISP_FILE_N
# variable becomes the file at the Nth path, readable only by the sprite user.
WRITE_SCRIPT = 'umask 077; mkdir -p ~/.wisp; printf "%s" "$WISP_FILE_{n}" > {path}'
# The repo's serve command, in its clone, with PORT set. It runs as a service, so it
# comes back when the sprite starts again, and the sprite's URL reaches its port.
SERVE_SCRIPT = """cd "$HOME/{folder}" 2>/dev/null || cd ~
export PORT={port}
exec bash -c {command} >> ~/.wisp/serve.log 2>&1
"""
# Exit 0 when something already answers on the port, so serving never starts twice.
ANSWERS = "(exec 3<>/dev/tcp/127.0.0.1/{port}) 2>/dev/null"
HOME_PREFIX = re.compile(r"^/home/[^/]+/")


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
    """Write a temp file and rename it, so a reader never sees a half-written ledger."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    temp.write_text(json.dumps(ledger, indent=2))
    os.replace(temp, path)


# ponytail: one lock per process; a file lock if two wisp processes start agents at once
LEDGER_LOCK = threading.Lock()


def record_agent(path: Path, name: str, record: dict) -> None:
    """Add one agent's record. Parallel starts each read, change, and write the ledger."""
    with LEDGER_LOCK:
        ledger = load_ledger(path)
        ledger[name] = record
        save_ledger(path, ledger)


def record_of(order: Order) -> dict:
    return {"task": order.prompt.splitlines()[0][:200], "repo": order.repo, "model": order.model}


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
    """`Read /home/sprite/wisp` for one tool call: its name and its main argument. A skill
    shows its name, and a subagent its type and task."""
    given = block.get("input") or {}
    args = [str(given[name]) for name in TOOL_ARGS if name in given]
    return " · ".join([block.get("name") or "tool", *args])[:160]


def blocks_of(entry: dict) -> list[dict]:
    content = (entry.get("message") or {}).get("content") or []
    return content if isinstance(content, list) else []


def reply_text(entry: dict) -> str:
    """What an assistant entry says, without its tool calls. "" for anything else."""
    if entry.get("type") != "assistant":
        return ""
    return "\n".join(b["text"] for b in blocks_of(entry) if b.get("type") == "text" and b.get("text"))


def tool_results(entries: list[dict]) -> dict[str, dict]:
    """What each tool call returned, by the call's id, from the log's user entries."""
    return {b.get("tool_use_id"): b for e in entries if e.get("type") == "user"
            for b in blocks_of(e) if b.get("type") == "tool_result"}


def result_text(result: dict) -> str:
    content = result.get("content")
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return str(content or "")


def tool_block(block: dict, result: dict | None) -> str:
    """`⚙ Bash · npm test`, and with its result, that output indented and cut short."""
    head = f"⚙ {tool_text(block)}"
    if not result:
        return head
    lines = result_text(result).splitlines()
    mark = "  ✗ " if result.get("is_error") else "  │ "
    shown = [mark + line[:RESULT_WIDTH] for line in lines[:RESULT_LINES]]
    if len(lines) > RESULT_LINES:
        shown.append(f"  … {len(lines) - RESULT_LINES} more lines")
    return "\n".join([head, *shown])


def assistant_line(entry: dict, results: dict[str, dict] | None = None) -> Line | None:
    """An assistant entry: its text, one line per tool call, and with results, their output."""
    results = results or {}
    text = reply_text(entry)
    tools = [tool_block(b, results.get(b.get("id"))) for b in blocks_of(entry)
             if b.get("type") == "tool_use"]
    if not (text or tools):
        return None
    return Line("response" if text else "tool", "\n".join(filter(None, [text, *tools])))


def prompt_line(entry: dict) -> Line:
    return Line("steer" if entry.get("steer") else "prompt", entry.get("text", ""))


def failed_result(entry: dict) -> Line | None:
    if not entry.get("is_error"):
        return None
    return Line("error", str(entry.get("result") or entry.get("subtype") or "failed"))


def failed_end(entry: dict) -> Line | None:
    return Line("error", f"Claude exited with {entry['exit']}") if entry.get("exit") else None


LINES = {"wisp.prompt": prompt_line, "result": failed_result, "wisp.end": failed_end}


def to_line(entry: dict, results: dict[str, dict] | None = None) -> Line | None:
    """One log entry as a transcript line, or None for what the transcript skips."""
    if entry.get("type") == "assistant":
        return assistant_line(entry, results)
    handler = LINES.get(entry.get("type"))
    return handler(entry) if handler else None


def transcript(entries: list[dict], outputs: bool = False) -> list[tuple[str, Line]]:
    """The whole transcript, oldest first, each line keyed by its place in the log. With
    outputs, each tool call carries what it returned (agent.log)."""
    results = tool_results(entries) if outputs else None
    return [(f"e{n}", line) for n, entry in enumerate(entries)
            if (line := to_line(entry, results))]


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


def env_file(env: dict[str, str]) -> str:
    """`export KEY='value'` lines for a turn to source."""
    return "".join(f"export {key}={shlex.quote(value)}\n" for key, value in env.items() if value)


def prompts_in(entries: list[dict]) -> int:
    return sum(1 for e in entries if e.get("type") == "wisp.prompt")


def prompt_entry(text: str, steer: bool = False) -> str:
    entry = {"type": "wisp.prompt", "text": text, "at": datetime.now(UTC).isoformat()}
    return json.dumps({**entry, "steer": True} if steer else entry)


@dataclass(frozen=True)
class Account:
    """Where the sprites live, and who can open their URLs."""

    org: str = ""  # the Fly.io organization's slug
    public_url: bool = False  # anyone with the link can open an agent's app, for UAT


class Sprites:
    ledger_path: Path = LEDGER_PATH  # what Wisp knows about each agent; tests point it elsewhere

    def __init__(self, client: SpritesClient, env: dict[str, str] | None = None,
                 identity: GitIdentity | None = None, account: Account = Account()):
        """`env` goes to every turn and to setup: the Claude token and any extras."""
        self.client = client
        self.env = env or {}
        self.identity = identity  # set on every sprite before an agent starts
        self.account = account
        self.working: set[str] = set()  # sprites whose agent was working at the last look

    @classmethod
    def connect(cls, account: Account, fly_token: str, env: dict[str, str],
                identity: GitIdentity | None = None) -> "Sprites":
        """A client on your Fly.io login: the fly token is traded for a Sprites token."""
        client = SpritesClient(token=SpritesClient.create_token(fly_token, account.org))
        return cls(client, env, identity, account)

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
        """The sprite's URL."""
        return self.client.get_sprite(name).url

    def shell(self, name: str) -> list[str]:
        """A console on the sprite, through `fly sprites` and your Fly.io login."""
        org = self.account.org
        return ["fly", "sprites", "console", "-s", name, *(["-o", org] if org else [])]

    # Agents: Claude Code, one per sprite, one turn at a time

    def agent_of(self, box: Box) -> Agent:
        """The sprite's agent. Its log is read only while the sprite is running.

        Sprites sometimes reports a working sprite as cold for one look, mid-turn (seen
        live). So a sprite that was working at the last look stays working for one more.
        """
        labels = box.labels
        agent = Agent(box.id, "claude", labels.get("wisp/model") or None, running=False,
                      preview=labels.get("wisp/task", ""))
        if not box.live:
            # ponytail: one-look grace for a status blip; a real stop shows on the next look.
            was_working = box.id in self.working
            self.working.discard(box.id)
            return replace(agent, running=was_working)
        entries = self._log(box.id)
        running = self._service_status(box.id) in WORKING
        (self.working.add if running else self.working.discard)(box.id)
        return replace(agent, running=running, prompts=prompts_in(entries))

    def events(self, name: str, agent_id: str | None = None,
               outputs: bool = False) -> list[tuple[str, Line]]:
        """The agent's whole transcript, oldest first, each line keyed by its log entry."""
        return transcript(self._log(name), outputs)

    def follow(self, name: str, agent_id: str | None = None, outputs: bool = False):
        """The transcript as it happens: (key, line, keys it replaces), while the turn runs.

        Sprites has no event stream, so this reads the log again every FOLLOW_SECONDS and
        yields what's new or changed. It ends one read after the turn does.
        """
        seen: dict[str, Line] = {}
        while True:
            running = self._service_status(name) in WORKING
            for key, line in self.events(name, agent_id, outputs):
                if seen.get(key) != line:
                    seen[key] = line
                    yield key, line, ()
            if not running:
                return
            time.sleep(FOLLOW_SECONDS)

    def results(self, name: str, agent_id: str | None = None) -> list[Result]:
        return to_results(self._log(name))

    def sprite_log(self, name: str) -> str:
        """The sprite's own side of things: setup output, Claude's stderr, and serve output."""
        run, served = self._read(name, RUN_LOG), self._read(name, SERVE_LOG)
        return f"setup and stderr\n{run}\nserve\n{served}"

    def start_agent(self, order: Order) -> tuple[str, str]:
        """A new agent with its own new sprite: this task, repo, and model.

        Creates the sprite, sets the git identity, clones the repo, runs the repo's setup
        command in the clone, and starts the first turn. Returns the sprite name twice:
        the agent and its sprite share it.
        """
        name = sprite_name(order.prompt)
        self.client.create_sprite(name, labels=[LABEL], wait_for_capacity=True)
        record = record_of(order)
        # The ledger says "setting up" until the turn starts, so no screen reads it as done.
        # ponytail: a process killed mid-setup leaves "running"; delete the sprite to clear it.
        record_agent(self.ledger_path, name, {**record, "setup": "running"})
        try:
            if self.account.public_url:
                self.client.update_url_settings(name, URLSettings(auth="public"))
            if script := self._setup_script(order):
                self._setup(name, script)
            self._turn(name, order.task())
        except Exception:
            record_agent(self.ledger_path, name, {**record, "setup": "failed"})
            raise
        record_agent(self.ledger_path, name, record)
        return name, name

    def prompt(self, name: str, agent: Agent, text: str) -> None:
        """A new turn that continues the conversation."""
        self._turn(name, text, resume=True)

    def steer(self, name: str, agent_id: str, text: str) -> None:
        """Sprites can't add to a running turn, so stop it and start one with the steer."""
        self.interrupt(name, agent_id)
        self._turn(name, text, resume=True, steer=True)

    def interrupt(self, name: str, agent_id: str | None = None) -> None:
        self.client.sprite(name).stop_service(SERVICE)

    def _turn(self, name: str, text: str, resume: bool = False, steer: bool = False) -> None:
        """Run one turn in the agent's repo, with the model the ledger recorded for it."""
        record = load_ledger(self.ledger_path).get(name, {})
        env = {**self.env, "WISP_TURN": secrets.token_hex(6), "WISP_PROMPT": text,
               "WISP_LINE": prompt_entry(text, steer), "WISP_MODEL": record.get("model", ""),
               "WISP_DIR": self._repo_folder(name), "WISP_CONTINUE": "1" if resume else ""}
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

    def _repo_folder(self, name: str) -> str:
        repo = load_ledger(self.ledger_path).get(name, {}).get("repo", "")
        return repo.split("/")[-1] if repo else ""

    # UAT

    def serve(self, name: str, command: str, port: int) -> str:
        """Run the repo's serve command for UAT and return the sprite's URL.

        It runs as a service whose port the URL reaches, so it comes back when the sprite
        starts again. Nothing new starts if something already answers on the port.
        """
        sprite = self.client.sprite(name)
        if sprite.run("bash", "-c", ANSWERS.format(port=port)).returncode != 0:
            script = SERVE_SCRIPT.format(folder=self._repo_folder(name), port=port,
                                         command=shlex.quote(command))
            self._write(name, {"~/.wisp/serve.sh": script})
            if any(s.name == APP for s in sprite.list_services()):
                sprite.delete_service(APP)
            sprite.create_service(APP, "bash", ["-l", f"{HOME}/.wisp/serve.sh"], http_port=port)
            sprite.start_service(APP)
        return self.desktop_url(name) or ""

    # Reading the sprite

    def artifacts(self, name: str) -> list[Artifact]:
        """Changed repos and files, and recent images, found by one shell call."""
        rows = [line.partition("\t")[::2] for line in self._bash(name, LIST_SCRIPT).splitlines()]
        images = {path for kind, path in rows if kind == "image"}
        return [Artifact(kind, HOME_PREFIX.sub("", path), path) for kind, path in rows
                if kind in ("diff", "file", "image") and path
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
        """The end of a file on the sprite, or "" when it doesn't exist yet.

        It travels gzipped: Sprites dropped about 1 in 5 reads of a 1.1 MB log, and
        none of 30 once gzip made it 320 KB.
        """
        script = f"{{ tail -n {LOG_LINES} {path} 2>/dev/null || true; }} | gzip -1"
        try:
            packed = self._run(name, script)
        except NetworkError:  # Sprites drops a read now and then on a busy sprite
            packed = self._run(name, script)  # read-only, so a second try is safe
        return gzip.decompress(packed).decode(errors="replace")

    def _bash(self, name: str, script: str, what: str = "Command",
              env: dict[str, str] | None = None) -> str:
        return self._run(name, script, what, env).decode(errors="replace")

    def _run(self, name: str, script: str, what: str = "Command",
             env: dict[str, str] | None = None) -> bytes:
        result = self.client.sprite(name).run("bash", "-lc", script, capture_output=True,
                                              timeout=SETUP_TIMEOUT_SECONDS, env=env)
        if result.returncode != 0:
            raise RuntimeError(f"{what} failed: {(result.stderr or b'').decode()[-300:]}")
        return result.stdout or b""

    def _write(self, name: str, files: dict[str, str]) -> None:
        """Private files on the sprite. Their contents travel in exec env, never in a command."""
        script = "; ".join(WRITE_SCRIPT.format(n=n, path=path) for n, path in enumerate(files))
        env = {f"WISP_FILE_{n}": text for n, text in enumerate(files.values())}
        self._bash(name, script, "Writing files", env)

    def _setup_script(self, order: Order) -> str:
        """Git credentials, the git identity, the clone, then the repo's setup command.

        With a GH_TOKEN, `gh auth setup-git` makes git use it, so the clone and the agent's
        pushes work. Claude is already on the image.
        """
        steps = ["gh auth setup-git"] if "GH_TOKEN" in self.env else []
        steps += [prepared] if (prepared := order.prepare_command(self.identity)) else []
        return " && ".join(steps)

    def _setup(self, name: str, script: str) -> None:
        """Run setup with its output kept in the run log; a failure shows its tail."""
        logged = f"mkdir -p ~/.wisp && {{ {script} ; }} >> {RUN_LOG} 2>&1 || " \
                 f"{{ tail -n 20 {RUN_LOG} >&2; exit 1; }}"
        self._bash(name, logged, "Setup", self.env)
