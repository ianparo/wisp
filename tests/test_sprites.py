import gzip
import json
import shlex
import threading
from subprocess import CompletedProcess
from types import SimpleNamespace

import pytest

from wisp.core import Agent, Box, GitIdentity, Line, Order
from wisp.sprites import (
    LABEL,
    SERVICE,
    TURN_SCRIPT,
    Account,
    Sprites,
    load_ledger,
    parse_log,
    record_agent,
    sprite_name,
    to_results,
    transcript,
)

LOG = "\n".join(json.dumps(e) for e in [
    {"type": "wisp.prompt", "text": "fix tests", "at": "2026-12-05T12:00:00+00:00"},
    {"type": "system", "subtype": "init", "session_id": "s1"},
    {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "I read the repo."},
        {"type": "tool_use", "name": "Bash", "input": {"command": "pytest"}}]}},
    {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t2", "name": "Read",
         "input": {"file_path": "/home/sprite/wisp/app.py"}}]}},
    {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t2", "content": "print('hi')"}]}},
    {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t3", "name": "Skill", "input": {"skill": "nw-deliver"}}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Ship it?"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "result": "Ship it?"},
    {"type": "wisp.end", "at": "2026-12-05T12:05:00+00:00", "exit": 0},
]) + '\n{"type": "assist'  # a line cut short by a stop


class FakeSprite:
    def __init__(self, owner, name):
        self.owner, self.name = owner, name

    def run(self, *args, capture_output=False, timeout=None, env=None):
        result = self._run(*args, capture_output=capture_output, timeout=timeout, env=env)
        if "| gzip" in args[-1]:  # a compressed read
            result.stdout = gzip.compress(result.stdout)
        return result

    def _run(self, *args, capture_output=False, timeout=None, env=None):
        self.owner.calls.append(("run", self.name, args, env))
        script = args[-1]
        if "log.jsonl" in script:
            return CompletedProcess(args, 0, self.owner.log.encode(), b"")
        if "/dev/tcp" in script:  # is something answering on the port?
            return CompletedProcess(args, 0 if self.owner.answers else 1, b"", b"")
        if args[0] == "cat":
            return CompletedProcess(args, 0, b"print('hi')", b"")
        return CompletedProcess(args, self.owner.exit_code, self.owner.stdout.encode(), b"boom")

    def list_services(self):
        status = self.owner.status
        return [SimpleNamespace(name=SERVICE, state=SimpleNamespace(status=status))] if status else []

    def __getattr__(self, verb):  # create_service, delete_service, start_service, stop_service
        return lambda *args, **kwargs: self.owner.calls.append((verb, self.name, args, kwargs))


class FakeClient:
    def __init__(self, status="running"):
        self.calls, self.log, self.stdout, self.exit_code = [], LOG, "", 0
        self.pages = []
        self.answers = True  # something already answers on a served port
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
    found = Sprites(client, env={"CLAUDE_CODE_OAUTH_TOKEN": "tok"},
                    identity=GitIdentity("Ian", "ian@example.com"))
    found.ledger_path = ledger
    return found


def with_ledger(found, tmp_path):
    found.ledger_path = tmp_path / "a.json"
    return found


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
    assert "setup" not in load_ledger(sprites.ledger_path)[name]  # set up: the turn runs


def test_the_ledger_says_setting_up_while_setup_runs(sprites, client, monkeypatch):
    seen = []
    monkeypatch.setattr(sprites, "_setup", lambda name, script: seen.append(
        load_ledger(sprites.ledger_path)[name].get("setup")))
    sprites.start_agent(Order("fix it", repo="tacoda/wisp"))
    assert seen == ["running"]


def test_a_log_read_travels_compressed(sprites, client):
    assert sprites.events("wisp-a")  # the fake gzips it; the read unzips it
    assert "| gzip" in script_run(client, "log.jsonl")[2][-1]


def test_a_read_retries_once_when_the_connection_drops(sprites, client, monkeypatch):
    from sprites.exceptions import NetworkError
    real, drops = FakeSprite.run, [NetworkError("WebSocket closed")]

    def flaky(self, *args, **kwargs):
        if drops:
            raise drops.pop()
        return real(self, *args, **kwargs)
    monkeypatch.setattr(FakeSprite, "run", flaky)
    assert sprites.events("wisp-a")  # the second try reads the log


def test_a_read_that_drops_twice_raises(sprites, client, monkeypatch):
    from sprites.exceptions import NetworkError

    def dropping(self, *args, **kwargs):
        raise NetworkError("WebSocket closed")
    monkeypatch.setattr(FakeSprite, "run", dropping)
    with pytest.raises(NetworkError):
        sprites.events("wisp-a")


def test_a_failed_setup_starts_no_agent(sprites, client):
    client.exit_code = 1
    with pytest.raises(RuntimeError, match="Setup failed: boom"):
        sprites.start_agent(Order("fix it", repo="tacoda/wisp"))
    assert not services(client, "create_service")
    [name] = [n for n in load_ledger(sprites.ledger_path) if n != "wisp-a"]
    assert load_ledger(sprites.ledger_path)[name]["setup"] == "failed"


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


def test_sprite_names_are_unique_and_short():
    name = sprite_name("Fix the flaky test in the payments module please")
    assert name.startswith("wisp-fix-the-flaky-test-") and len(name) <= 55
    assert sprite_name("x") != sprite_name("x")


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


def test_a_public_url_is_set_only_when_asked(client, tmp_path):
    with_ledger(Sprites(client), tmp_path).start_agent(Order("go"))
    assert not services(client, "update_url_settings")
    with_ledger(Sprites(client, account=Account(public_url=True)), tmp_path).start_agent(
        Order("go"))
    assert services(client, "update_url_settings")[0][2] == "public"


def test_a_github_token_sets_up_git_before_the_clone(client, tmp_path):
    with_token = with_ledger(
        Sprites(client, env={"GH_TOKEN": "gho", "CLAUDE_CODE_OAUTH_TOKEN": "t"}), tmp_path)
    with_token.start_agent(Order("go", repo="tacoda/wisp"))
    setup = script_run(client, "gh repo clone")[2][-1]
    assert setup.index("gh auth setup-git") < setup.index("gh repo clone")


def test_no_github_token_skips_git_setup(sprites, client):
    sprites.start_agent(Order("go", repo="tacoda/wisp"))
    assert "setup-git" not in script_run(client, "gh repo clone")[2][-1]


def test_events_show_prompts_replies_and_tool_calls_keyed_by_log_entry(sprites):
    lines = dict(sprites.events("wisp-a"))
    assert lines["e0"] == Line("prompt", "fix tests")
    assert lines["e2"] == Line("response", "I read the repo.\n⚙ Bash · pytest")
    assert lines["e3"] == Line("tool", "⚙ Read · /home/sprite/wisp/app.py")
    assert lines["e5"] == Line("tool", "⚙ Skill · nw-deliver")  # a skill shows its name
    assert lines["e6"] == Line("response", "Ship it?")


def test_with_outputs_each_tool_call_carries_what_it_returned():
    lines = dict(transcript(parse_log(LOG), outputs=True))
    assert lines["e3"] == Line("tool", "⚙ Read · /home/sprite/wisp/app.py\n  │ print('hi')")


def test_a_failed_turn_shows_as_an_error(sprites, client):
    client.log = json.dumps({"type": "wisp.end", "at": "2026-12-05T12:00:00Z", "exit": 1})
    assert sprites.events("wisp-a") == [("e0", Line("error", "Claude exited with 1"))]


def test_a_steer_shows_as_a_steer_in_the_transcript(client):
    client.log = json.dumps({"type": "wisp.prompt", "text": "this way", "steer": True})
    assert transcript(parse_log(client.log)) == [("e0", Line("steer", "this way"))]


def test_follow_yields_what_is_new_until_the_turn_ends(sprites, client, monkeypatch):
    monkeypatch.setattr("wisp.sprites.time.sleep", lambda seconds: setattr(client, "status", ""))
    followed = list(sprites.follow("wisp-a"))
    assert [key for key, _, _ in followed] == ["e0", "e2", "e3", "e5", "e6"]
    assert all(replaces == () for _, _, replaces in followed)  # a second read adds nothing


def test_shell_and_url(sprites):
    assert sprites.read_text("wisp-a", "/home/sprite/wisp/app.py") == "print('hi')"
    assert sprites.shell("wisp-a") == ["fly", "sprites", "console", "-s", "wisp-a"]
    sprites.account = Account(org="dev-parento")
    assert sprites.shell("wisp-a")[-2:] == ["-o", "dev-parento"]
    assert sprites.desktop_url("wisp-a") == "https://wisp-a.sprites.app"


def test_setup_installs_your_tools_then_clones_then_runs_the_repos_setup(sprites, client):
    sprites.start_agent(Order("go", repo="tacoda/wisp", setup="make setup",
                              tools="claude plugin install caveman@tacoda"))
    setup = script_run(client, "gh repo clone")[2][-1]
    order = ["claude plugin install caveman@tacoda", "gh repo clone", "make setup"]
    assert [setup.index(step) for step in order] == sorted(setup.index(step) for step in order)
    assert "cd ~/wisp && (set -e\nmake setup\n)" in setup


def test_serve_runs_the_repos_command_as_a_service_on_its_port(sprites, client):
    client.answers = False  # nothing answers on the port yet
    url = sprites.serve("wisp-a", "make serve", 8000)
    script = script_run(client, "serve.sh")[3]["WISP_FILE_0"]
    assert 'cd "$HOME/wisp"' in script and "export PORT=8000" in script
    assert "exec bash -c 'make serve' >> ~/.wisp/serve.log" in script
    [created] = services(client, "create_service")
    assert created[2] == ("wisp-app", "bash", ["-l", "/home/sprite/.wisp/serve.sh"])
    assert created[3] == {"http_port": 8000} and url == "https://wisp-a.sprites.app"


def test_serve_starts_nothing_when_the_port_already_answers(sprites, client):
    assert sprites.serve("wisp-a", "make serve", 8000) == "https://wisp-a.sprites.app"
    assert not services(client, "create_service")


def test_sprite_log_holds_setup_stderr_and_serve_output(sprites):
    assert sprites.sprite_log("wisp-a").startswith("setup and stderr\n")


def test_parallel_records_all_land_in_the_ledger(tmp_path):
    path = tmp_path / "agents.json"
    threads = [threading.Thread(target=record_agent, args=(path, f"wisp-{i}", {"model": "opus"}))
               for i in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(load_ledger(path)) == 40
