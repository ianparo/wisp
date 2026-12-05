from wisp.core import Agent, Box, Line
from wisp.logs import save_logs
from wisp.view import Pick


def pick(name):
    return Pick(Box("wisp-fix-1a2b", name, "running", live=True),
                Agent("wisp-fix-1a2b", "claude", None, False))


class FakeSprites:
    def events(self, name, agent_id, outputs=False):
        assert outputs  # the saved log keeps every tool's output
        return [("e1", Line("prompt", "fix tests")), ("e2", Line("tool", "⚙ Bash · ls\n  │ a"))]

    def sprite_log(self, name):
        return "setup and stderr\nCloning into 'wisp'...\nserve\n"


def test_an_agents_logs_are_saved_under_its_sprites_name(tmp_path):
    folder = save_logs(FakeSprites(), pick("wisp-fix-1a2b"), tmp_path)
    assert folder == tmp_path / "wisp-fix-1a2b"
    assert (folder / "agent.log").read_text() == "fix tests\n⚙ Bash · ls\n  │ a\n"
    assert (folder / "sprite.log").read_text() == "setup and stderr\nCloning into 'wisp'...\nserve\n"


def test_a_sprite_name_never_escapes_the_logs_folder(tmp_path):
    folder = save_logs(FakeSprites(), pick("../../etc"), tmp_path)
    assert folder.parent == tmp_path
