import io
from datetime import UTC, datetime

from wisp.cli import Streams, parser
from wisp.commands import dispatch
from wisp.core import Agent, Box, Line, Result

T = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
WORKING = Box("wisp-fix-the-flaky-test-1a2b", "wisp-fix-the-flaky-test-1a2b", "running",
              live=True, labels={"wisp/repo": "tacoda/wisp"})
ASKING = Box("wisp-bump-textual-3c4d", "wisp-bump-textual-3c4d", "cold", live=False)
DONE = Box("wisp-write-the-adr-5e6f", "wisp-write-the-adr-5e6f", "running", live=True)


class FakeSprites:
    def __init__(self):
        self.calls = []

    def boxes(self):
        return [WORKING, ASKING, DONE]

    def agent_of(self, box):
        task = box.name.removeprefix("wisp-").rsplit("-", 1)[0].replace("-", " ")
        return Agent(box.id, "claude", None, running=box is WORKING, preview=task)

    def results(self, name, agent_id):
        self.calls.append(("results", name))
        text = "Push it?" if name == ASKING.id else "Wrote docs/adr/0004.md."
        return [Result(text, T.replace(minute=5)), Result("First look done.", T)]  # newest first

    def events(self, name, agent_id, outputs=False):
        return [("e1", Line("prompt", "write the adr"))]

    def sprite_log(self, name):
        return "setup and stderr\n\nserve\n"

    def __getattr__(self, name):
        def record(*args):
            self.calls.append((name, *args))
        return record


def run(argv, stdin="", sprites=None):
    sprites = sprites or FakeSprites()
    out, err = io.StringIO(), io.StringIO()
    args = parser().parse_args(argv)
    code = dispatch(args, sprites, Streams(out=out, err=err, stdin=io.StringIO(stdin)))
    return code, sprites, out.getvalue(), err.getvalue()


def changes(sprites):
    return [call for call in sprites.calls if call[0] != "results"]


def test_agents_lists_each_with_the_status_words_the_tui_uses():
    code, sprites, out, _ = run(["agents"])
    lines = out.splitlines()
    assert code == 0 and len(lines) == 3
    assert lines[0].startswith("● working") and WORKING.name in lines[0]
    assert lines[1].startswith("✓ done, cold") and ASKING.name in lines[1]
    assert lines[2].startswith("✓ done") and "tacoda/wisp" not in lines[2]
    assert ("results", ASKING.id) not in sprites.calls  # a cold sprite isn't read


def test_an_agent_is_named_by_its_sprite_name_or_a_unique_prefix():
    for name in (DONE.name, "wisp-wr"):
        code, sprites, _, _ = run(["prompt", name, "open a PR"])
        assert code == 0 and changes(sprites)[-1][:2] == ("prompt", DONE.id)


def test_an_unknown_or_ambiguous_name_says_why():
    code, sprites, _, err = run(["prompt", "nope", "hi"])
    assert code == 2 and "no agent matches nope" in err and changes(sprites) == []
    code, _, _, err = run(["prompt", "wisp-", "hi"])
    assert code == 2 and WORKING.name in err and DONE.name in err


def test_prompt_sends_to_a_cold_agent_and_reads_stdin_for_dash():
    code, sprites, out, _ = run(["prompt", "wisp-bump", "-"], stdin="yes, push it\n")
    assert code == 0 and changes(sprites)[0][3] == "yes, push it"
    assert ASKING.name in out


def test_steer_and_interrupt_need_a_working_agent():
    code, sprites, _, _ = run(["steer", "wisp-fix", "this way"])
    assert code == 0 and changes(sprites) == [("steer", WORKING.id, WORKING.id, "this way")]
    code, sprites, _, _ = run(["interrupt", "wisp-fix"])
    assert code == 0 and changes(sprites) == [("interrupt", WORKING.id, WORKING.id)]
    code, sprites, _, err = run(["steer", "wisp-write", "this way"])
    assert code == 2 and "isn't working" in err and changes(sprites) == []


def test_results_show_the_newest_reply_or_all_of_them():
    _, _, out, _ = run(["results", "wisp-write"])
    assert out == "Wrote docs/adr/0004.md.\n"
    _, _, out, _ = run(["results", "wisp-write", "--all"])
    assert out.index("Wrote docs/adr/0004.md.") < out.index("First look done.")


def test_destroy_asks_first_saves_the_logs_and_then_destroys(tmp_path, monkeypatch):
    monkeypatch.setattr("wisp.commands.LOGS", tmp_path)
    code, sprites, _, err = run(["destroy", "wisp-write"], stdin="n\n")
    assert code == 1 and changes(sprites) == [] and f"Kept {DONE.name}" in err
    code, sprites, _, _ = run(["destroy", "wisp-write"], stdin="y\n")
    assert code == 0 and changes(sprites) == [("delete", DONE.id)]
    assert (tmp_path / DONE.name / "agent.log").exists()
    code, sprites, _, _ = run(["destroy", "wisp-write", "--yes"])
    assert code == 0 and changes(sprites) == [("delete", DONE.id)]
