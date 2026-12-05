import io

import pytest

from wisp.cli import Streams, parser, start_agents
from wisp.core import Order


class FakeSprites:
    def __init__(self, fail_on: str = ""):
        self.orders = []
        self.fail_on = fail_on

    def start_agent(self, order: Order):
        self.orders.append(order)
        if order.prompt == self.fail_on:
            raise RuntimeError("Setup failed: auth")
        return "wisp-fix-it-3fa2", "wisp-fix-it-3fa2"


def run(argv, stdin="", sprites=None):
    sprites = sprites or FakeSprites()
    out, err = io.StringIO(), io.StringIO()
    args = parser().parse_args(["agent", *argv])
    code = start_agents(args, lambda: sprites,
                        Streams(out=out, err=err, stdin=io.StringIO(stdin)))
    return code, sprites.orders, out.getvalue() + err.getvalue()


def test_flags_make_one_order():
    code, orders, out = run(["--repo", "tacoda/wisp", "--model", "opus", "fix it"])
    assert code == 0 and "ok    wisp-fix-it-3fa2" in out
    assert orders == [Order(prompt="fix it", model="opus", repo="tacoda/wisp")]


def test_prompt_from_stdin_and_from_a_file(tmp_path):
    _, orders, _ = run(["-"], stdin="from stdin\n")
    assert orders[0].prompt == "from stdin"
    (tmp_path / "task.md").write_text("from file")
    _, orders, _ = run(["--prompt-file", str(tmp_path / "task.md")])
    assert orders[0].prompt == "from file"


def test_orders_file_fans_out_with_flags_as_defaults(tmp_path):
    (tmp_path / "issue.md").write_text("issue body")
    (tmp_path / "sprint.toml").write_text('''
[[order]]
repo = "tacoda/wisp"
prompt = "first"

[[order]]
model = "sonnet"
prompt_file = "issue.md"
''')
    code, orders, _ = run(["--orders", str(tmp_path / "sprint.toml"), "--model", "opus"])
    assert code == 0
    first, second = sorted(orders, key=lambda o: o.prompt)
    assert (first.model, first.repo) == ("opus", "tacoda/wisp")
    assert (second.model, second.prompt) == ("sonnet", "issue body")


def test_one_failed_order_does_not_stop_the_rest(tmp_path):
    (tmp_path / "o.toml").write_text(
        '[[order]]\nprompt = "bad"\n[[order]]\nprompt = "good"\n')
    code, orders, out = run(["--orders", str(tmp_path / "o.toml")],
                            sprites=FakeSprites(fail_on="bad"))
    assert code == 1 and len(orders) == 2
    assert "FAIL  bad: Setup failed: auth" in out and "good" in out


@pytest.mark.parametrize("argv, message", [
    ([], "needs a prompt"),
    (["--repo", "not a repo", "x"], "owner/name"),
])
def test_bad_input_fails_before_any_agent(argv, message):
    code, orders, out = run(argv)
    assert code == 2 and orders == [] and message in out


def test_unknown_keys_in_an_order_file_are_rejected(tmp_path):
    (tmp_path / "o.toml").write_text('[[order]]\nprompt = "a"\nsandbox = "x"\n')
    code, _, out = run(["--orders", str(tmp_path / "o.toml")])
    assert code == 2 and "sandbox" in out


def test_quitting_does_not_wait_for_a_stuck_thread():
    import threading
    import time

    from textual import work
    from textual.app import App

    from wisp.cli import run_tui

    release = threading.Event()

    class Stuck(App):
        def on_mount(self):
            self.wait_forever()
            self.set_timer(0.2, self.exit)

        @work(thread=True)
        def wait_forever(self):
            release.wait()  # like a stream blocked in a network read

    app, codes = Stuck(), []
    app.run_async = lambda: App.run_async(app, headless=True)
    started = time.monotonic()
    run_tui(app, exit_process=codes.append)
    release.set()
    assert codes == [0] and time.monotonic() - started < 5


def test_setup_comes_from_the_flag_or_the_order_file(tmp_path):
    (tmp_path / "rails.sh").write_text("bundle install")
    (tmp_path / "node.sh").write_text("npm ci")
    _, orders, _ = run(["--setup", str(tmp_path / "rails.sh"), "go"])
    assert orders[0].setup == "bundle install"
    (tmp_path / "o.toml").write_text('[[order]]\nprompt = "a"\nsetup = "node.sh"\n')
    _, orders, _ = run(["--orders", str(tmp_path / "o.toml")])
    assert orders[0].setup == "npm ci"


def test_a_missing_setup_script_fails_before_any_agent(tmp_path):
    code, orders, out = run(["--setup", str(tmp_path / "gone.sh"), "go"])
    assert code == 2 and orders == [] and "gone.sh" in out


def test_the_configs_repo_defaults_fill_what_an_order_leaves_out(tmp_path):
    (tmp_path / "claimdet.sh").write_text("bundle install")
    defaults = {"ianparo/claimdet": (str(tmp_path / "claimdet.sh"), "bin/dev", "npx playwright test")}
    sprites = FakeSprites()
    args = parser().parse_args(["agent", "--repo", "ianparo/claimdet", "go"])
    start_agents(args, lambda: sprites, Streams(out=io.StringIO(), err=io.StringIO()),
                 defaults=lambda repo: defaults.get(repo, ("", "", "")))
    first = sprites.orders[0]
    assert (first.setup, first.serve, first.evidence) == (
        "bundle install", "bin/dev", "npx playwright test")
    args = parser().parse_args(["agent", "--repo", "ianparo/claimdet", "--serve", "make up", "go"])
    start_agents(args, lambda: sprites, Streams(out=io.StringIO(), err=io.StringIO()),
                 defaults=lambda repo: defaults.get(repo, ("", "", "")))
    assert sprites.orders[1].serve == "make up"  # the flag wins
