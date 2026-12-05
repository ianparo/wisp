import json
import shlex
from datetime import UTC, datetime
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest

from wisp.core import Agent, Box, Checkpoint, GitIdentity, Line, Order
from wisp.sprites import (
    LABEL,
    SERVICE,
    TURN_SCRIPT,
    Sprites,
    load_ledger,
    parse_log,
    sprite_name,
    to_results,
)

LOG = "\n".join(json.dumps(e) for e in [
    {"type": "wisp.prompt", "text": "fix tests", "at": "2026-12-05T12:00:00+00:00"},
    {"type": "system", "subtype": "init", "session_id": "s1"},
    {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "I read the repo."},
        {"type": "tool_use", "name": "Bash", "input": {"command": "pytest"}}]}},
    {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Read", "input": {"file_path": "/home/sprite/wisp/app.py"}}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Ship it?"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "Ship it?"},
    {"type": "wisp.end", "at": "2026-12-05T12:05:00+00:00", "exit": 0},
]) + '\n{"type": "assist'  # a line cut short by a stop


class FakeSprite:
    def __init__(self, owner, name):
        self.owner, self.name = owner, name

    def run(self, *args, capture_output=False, timeout=None, env=None):
        self.owner.calls.append(("run", self.name, args, env))
        script = args[-1]
        if "log.jsonl" in script:
            return CompletedProcess(args, 0, self.owner.log.encode(), b"")
        if args[0] == "cat":
            return CompletedProcess(args, 0, b"print('hi')", b"")
        return CompletedProcess(args, self.owner.exit_code, self.owner.stdout.encode(), b"boom")

    def list_checkpoints(self):
        return [SimpleNamespace(id="Current", comment="", create_time=None),
                SimpleNamespace(id="v1", comment="", create_time=datetime(2026, 12, 5, 9, tzinfo=UTC)),
                SimpleNamespace(id="v2", comment="tests pass",
                                create_time=datetime(2026, 12, 5, 11, tzinfo=UTC))]

    def create_checkpoint(self, comment=""):
        self.owner.calls.append(("create_checkpoint", self.name, comment))
        return iter(self.owner.stream)

    def restore_checkpoint(self, checkpoint_id):
        self.owner.calls.append(("restore_checkpoint", self.name, checkpoint_id))
        return iter(self.owner.stream)

    def list_services(self):
        status = self.owner.status
        return [SimpleNamespace(name=SERVICE, state=SimpleNamespace(status=status))] if status else []

    def __getattr__(self, verb):  # create_service, delete_service, start_service, stop_service
        return lambda *args, **kwargs: self.owner.calls.append((verb, self.name, args, kwargs))


class FakeClient:
    def __init__(self, status="running"):
        self.calls, self.log, self.stdout, self.exit_code = [], LOG, "", 0
        self.stream = [SimpleNamespace(type="info", data="done", error=None)]
        self.pages = []
        self.status = status  # the agent service's status, or "" for no service

    def list_sprites(self, options):
        self.pages.append(options)
        listed = self.listed()
        if options.continuation_token is None:
            return SimpleNamespace(sprites=listed[:1], has_more=True, next_continuation_token="p2")
        return SimpleNamespace(sprites=listed[1:], has_more=False, next_continuation_token=None)

    def listed(self):
        info = {"primary_region": "ord", "url": "https://wisp-a.sprites.app", "created_at": None}
        return [SimpleNamespace(name="wisp-a", status="running", labels=[LABEL], **info),
                SimpleNamespace(name="wisp-b", status="cold", labels=[], **info)]

    def sprite(self, name):
        return FakeSprite(self, name)

    def get_sprite(self, name):
        return SimpleNamespace(url=f"https://{name}.sprites.app")

    def create_sprite(self, name, **kwargs):
        self.calls.append(("create_sprite", name, kwargs))

    def update_url_settings(self, name, settings):
        self.calls.append(("update_url_settings", name, settings.auth))

    def destroy_sprite(self, name):
        self.calls.append(("destroy_sprite", name))


@pytest.fixture
def client():
    return FakeClient()


@pytest.fixture
def sprites(client, tmp_path):
    ledger = tmp_path / "agents.json"
    ledger.write_text(json.dumps({"wisp-a": {"task": "fix tests", "repo": "tacoda/wisp",
                                             "model": "opus"}}))
    return Sprites(client, env={"CLAUDE_CODE_OAUTH_TOKEN": "tok"},
                   identity=GitIdentity("Ian", "ian@example.com"), ledger_path=ledger)


def services(client, verb):
    return [c for c in client.calls if c[0] == verb]


def script_run(client, text):
    """The exec whose script mentions this text."""
    return next(c for c in services(client, "run") if text in c[2][-1])


def turn_env(client):
    """What the last turn's env file sets, as a dict."""
    text = [c for c in services(client, "run") if "turn.env" in c[2][-1]][-1][3]["WISP_FILE_0"]
    pairs = (word.partition("=") for word in shlex.split(text) if word != "export")
    return {key: value for key, _, value in pairs}


def test_boxes_lists_wisp_sprites_by_prefix_and_reads_the_ledger(sprites, client):
    boxes = sprites.boxes()
    assert [p.prefix for p in client.pages] == ["wisp-", "wisp-"]  # every page
    assert [b.id for b in boxes] == ["wisp-a", "wisp-b"]
    assert boxes[0].live and not boxes[1].live
    assert boxes[0].labels == {"wisp/task": "fix tests", "wisp/repo": "tacoda/wisp",
                               "wisp/model": "opus"}


def test_a_sleeping_agent_is_never_read(sprites, client):
    agent = sprites.agent_of(Box("wisp-b", "wisp-b", "cold", live=False,
                                 labels={"wisp/task": "write docs"}))
    assert agent == Agent("wisp-b", "claude", None, running=False, preview="write docs")
    assert client.calls == []


def test_a_cold_blip_right_after_working_keeps_it_working_for_one_look(sprites):
    up, blip = sprites.boxes()[0], Box("wisp-a", "wisp-a", "cold", live=False)
    assert sprites.agent_of(up).running
    assert sprites.agent_of(blip).running  # Sprites said cold mid-turn once
    assert not sprites.agent_of(blip).running  # still cold: it really sleeps


def test_a_running_agent_reads_its_service_and_log(sprites):
    box = sprites.boxes()[0]
    agent = sprites.agent_of(box)
    assert agent.running and agent.prompts == 1 and agent.model == "opus"


def test_results_are_replies_with_text_newest_first():
    results = to_results(parse_log(LOG))
    assert [r.text for r in results] == ["Ship it?", "I read the repo."]
    assert results[0].at.hour == 12 and results[0].at.minute == 5


def test_events_show_prompts_replies_and_tool_calls(sprites):
    lines = sprites.events("wisp-a")
    assert lines[0] == Line("prompt", "fix tests")
    assert lines[1] == Line("response", "I read the repo.\n⚙ Bash · pytest")
    assert lines[2] == Line("tool", "⚙ Read · /home/sprite/wisp/app.py")
    assert lines[-1] == Line("response", "Ship it?")


def test_a_failed_turn_shows_as_an_error(sprites, client):
    client.log = json.dumps({"type": "wisp.end", "at": "2026-12-05T12:00:00Z", "exit": 1})
    assert sprites.events("wisp-a") == [Line("error", "Claude exited with 1")]


def test_start_agent_makes_a_sprite_sets_it_up_and_starts_the_first_turn(sprites, client):
    client.status = ""
    name, agent_id = sprites.start_agent(Order("fix the flaky test", model="opus",
                                               repo="tacoda/wisp"))
    assert name == agent_id and name.startswith("wisp-fix-the-flaky-test-")
    assert services(client, "create_sprite")[0][2] == {"labels": [LABEL], "wait_for_capacity": True}
    setup = script_run(client, "gh repo clone")[2][-1]
    assert "ian@example.com" in setup and "gh repo clone tacoda/wisp ~/wisp" in setup
    assert "install" not in setup  # Claude is already on the sprite
    assert script_run(client, "gh repo clone")[3] == {"CLAUDE_CODE_OAUTH_TOKEN": "tok"}
    env = turn_env(client)
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"
    assert env["WISP_PROMPT"].startswith("fix the flaky test") and env["WISP_DIR"] == "wisp"
    assert env["WISP_MODEL"] == "opus" and "WISP_CONTINUE" not in env
    assert services(client, "start_service")
    assert load_ledger(sprites.ledger_path)[name]["task"] == "fix the flaky test"


def test_a_failed_setup_starts_no_agent(sprites, client):
    client.exit_code = 1
    with pytest.raises(RuntimeError, match="Setup failed: boom"):
        sprites.start_agent(Order("fix it", repo="tacoda/wisp"))
    assert not services(client, "create_service")


def test_the_turn_uses_the_subscription_not_an_api_key():
    assert "unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN" in TURN_SCRIPT
    assert TURN_SCRIPT.index("unset ANTHROPIC_API_KEY") < TURN_SCRIPT.index("claude -p")
    assert "--bare" not in TURN_SCRIPT


def test_a_follow_up_continues_the_conversation_in_the_repo(sprites, client):
    client.status = "stopped"
    sprites.prompt("wisp-a", Agent("wisp-a", "claude", "opus", running=False), "Approved.")
    assert services(client, "delete_service")  # the last turn's service goes first
    env = turn_env(client)
    assert env["WISP_CONTINUE"] == "1" and env["WISP_DIR"] == "wisp"
    assert json.loads(env["WISP_LINE"])["text"] == "Approved."


def test_steer_stops_the_turn_then_starts_one_with_the_steer(sprites, client):
    sprites.steer("wisp-a", "wisp-a", "use pytest -x")
    verbs = [c[0] for c in client.calls]
    assert verbs.index("stop_service") < verbs.index("create_service")
    assert turn_env(client)["WISP_MODEL"] == "opus"


def test_delete_destroys_the_sprite_and_forgets_it(sprites, client):
    sprites.delete("wisp-a")
    assert ("destroy_sprite", "wisp-a") in client.calls
    assert load_ledger(sprites.ledger_path) == {}


def test_artifacts_drop_the_home_folder_from_titles(sprites, client):
    client.stdout = ("diff\t/home/sprite/wisp\nfile\t/home/sprite/wisp/app.py\n"
                     "file\t/home/sprite/wisp/shot.png\nimage\t/home/sprite/wisp/shot.png\n")
    found = sprites.artifacts("wisp-a")
    assert [(a.kind, a.title) for a in found] == [("diff", "wisp"), ("file", "wisp/app.py"),
                                                  ("image", "wisp/shot.png")]


def test_read_text_and_shell_and_url(sprites):
    assert sprites.read_text("wisp-a", "/home/sprite/wisp/app.py") == "print('hi')"
    assert sprites.shell("wisp-a") == ["sprite", "console", "-s", "wisp-a"]
    assert sprites.desktop_url("wisp-a") == "https://wisp-a.sprites.app"


def test_sprite_names_are_unique_and_short():
    name = sprite_name("Fix the flaky test in the payments module please")
    assert name.startswith("wisp-fix-the-flaky-test-") and len(name) <= 55
    assert sprite_name("x") != sprite_name("x")


def test_checkpoints_list_newest_first(sprites):
    assert [c.id for c in sprites.checkpoints("wisp-a")] == ["v2", "v1"]
    assert sprites.checkpoints("wisp-a")[0] == Checkpoint(
        "v2", "tests pass", datetime(2026, 12, 5, 11, tzinfo=UTC))


def test_save_and_restore_a_checkpoint(sprites, client):
    sprites.save_checkpoint("wisp-a", "before refactor")
    sprites.restore_checkpoint("wisp-a", "v1")
    assert ("create_checkpoint", "wisp-a", "before refactor") in client.calls
    assert ("restore_checkpoint", "wisp-a", "v1") in client.calls


def test_an_error_in_the_stream_fails_the_restore(sprites, client):
    client.stream = [SimpleNamespace(type="error", data=None, error="disk busy")]
    with pytest.raises(RuntimeError, match="Restore failed: disk busy"):
        sprites.restore_checkpoint("wisp-a", "v1")


def test_no_secret_or_prompt_goes_into_the_service_env(sprites, client):
    sprites.prompt("wisp-a", Agent("wisp-a", "claude", "opus", running=False), "hi")
    [created] = services(client, "create_service")
    assert created[2] == (SERVICE, "bash", ["-l", "/home/sprite/.wisp/turn.sh"])
    assert "env" not in created[3]
    write = script_run(client, "turn.env")
    assert "umask 077" in write[2][-1] and "tok" not in write[2][-1]  # contents ride in env


def test_the_turn_reads_its_env_file_once_and_a_restart_stops():
    assert TURN_SCRIPT.index("rm -f ~/.wisp/turn.env") < TURN_SCRIPT.index("claude -p")
    assert TURN_SCRIPT.startswith("cd ~\nif [ ! -e ~/.wisp/turn.env ]; then sprite-env services stop")


def test_the_order_setup_script_runs_in_the_repo_after_the_clone(sprites, client):
    sprites.start_agent(Order("go", repo="tacoda/wisp", setup="npm ci\n"))
    assert script_run(client, "setup.sh")[3]["WISP_FILE_0"] == "npm ci\n"
    setup = script_run(client, "gh repo clone")[2][-1]
    assert setup.index("gh repo clone") < setup.index("cd ~/wisp && bash ~/.wisp/setup.sh")


def test_a_public_url_is_set_only_when_asked(client, tmp_path):
    Sprites(client, ledger_path=tmp_path / "a.json").start_agent(Order("go"))
    assert not services(client, "update_url_settings")
    Sprites(client, ledger_path=tmp_path / "a.json", public_url=True).start_agent(Order("go"))
    assert services(client, "update_url_settings")[0][2] == "public"


def test_a_github_token_sets_up_git_before_the_clone(client, tmp_path):
    with_token = Sprites(client, env={"GH_TOKEN": "gho", "CLAUDE_CODE_OAUTH_TOKEN": "t"},
                         ledger_path=tmp_path / "a.json")
    with_token.start_agent(Order("go", repo="tacoda/wisp"))
    setup = script_run(client, "gh repo clone")[2][-1]
    assert setup.index("gh auth setup-git") < setup.index("gh repo clone")


def test_no_github_token_skips_git_setup(sprites, client):
    sprites.start_agent(Order("go", repo="tacoda/wisp"))
    assert "setup-git" not in script_run(client, "gh repo clone")[2][-1]


def test_serve_runs_the_command_in_the_repo_on_port_8080(sprites, client):
    sprites.serve("wisp-a", "npm run dev -- --host 0.0.0.0")
    script = script_run(client, "serve.sh")[3]["WISP_FILE_0"]
    assert 'cd "$HOME/wisp"' in script and "export PORT=8080" in script
    assert "exec bash -c 'npm run dev -- --host 0.0.0.0' >> ~/.wisp/serve.log" in script
    [created] = services(client, "create_service")
    assert created[2] == ("wisp-app", "bash", ["-l", "/home/sprite/.wisp/serve.sh"])
    assert created[3] == {"http_port": 8080}
    assert services(client, "start_service")


def test_the_ledger_keeps_each_agents_serve_command(sprites):
    name, _ = sprites.start_agent(Order("go", serve="bin/dev"))
    assert load_ledger(sprites.ledger_path)[name]["serve"] == "bin/dev"


def test_evidence_runs_in_the_repo_against_the_served_app(sprites, client):
    client.exit_code = 1  # a failing suite still leaves its evidence
    assert sprites.evidence("wisp-a", "npx playwright test") == 1
    [run] = [c for c in services(client, "run") if "EVIDENCE_DIR" in c[2][-1]]
    script = run[2][-1]
    assert script.startswith("rm -rf ~/.wisp/evidence && mkdir -p ~/.wisp/evidence")
    assert 'cd "$HOME/wisp"' in script and 'BASE_URL="http://localhost:8080"' in script
    assert "bash -c 'npx playwright test' > ~/.wisp/evidence.log" in script
    assert run[3] == {"CLAUDE_CODE_OAUTH_TOKEN": "tok"}


def test_evidence_files_are_listed_as_evidence(sprites, client):
    client.stdout = ("evidence\t/home/sprite/.wisp/evidence/home.png\n"
                     "image\t/tmp/shot.png\n")
    found = sprites.artifacts("wisp-a")
    assert [(a.kind, a.title) for a in found] == [("evidence", ".wisp/evidence/home.png"),
                                                  ("image", "/tmp/shot.png")]
