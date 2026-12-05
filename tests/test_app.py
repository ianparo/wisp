from datetime import UTC, datetime
from inspect import iscoroutinefunction

from textual.widgets import RichLog, Select, Static

from wisp.app import Wisp
from wisp.config import Settings
from wisp.console import Console
from wisp.core import Agent, Artifact, Box, Checkpoint, Line, Order, Result
from wisp.dashboard import Dashboard
from wisp.message_bar import MessageBar

BOX = "wisp-fix-tests-1a2b"
OFF = "wisp-docs-3c4d"
RUNNING = Agent(BOX, "claude", None, running=True, preview="fix tests", prompts=1)
IDLE = Agent(BOX, "claude", None, running=False, preview="fix tests", prompts=1)
BASH = ["bash", "--norc", "--noprofile", "-i"]
LABELS = {"wisp/task": "fix tests", "wisp/repo": "tacoda/wisp"}


class FakeSprites:
    """Same methods as wisp.sprites.Sprites. Records every call that changes something."""

    def __init__(self, agent=RUNNING):
        self.calls = []
        self.agent = agent

    def __getattr__(self, name):
        def record(*args):
            self.calls.append((name, *args))
        return record

    def boxes(self):
        return [Box(BOX, BOX, "running", live=True, labels=LABELS),
                Box(OFF, OFF, "cold", live=False, labels={"wisp/task": "write docs"})]

    def agent_of(self, box):
        if box.live:
            return self.agent
        return Agent(box.id, "claude", None, running=False, preview=box.labels["wisp/task"])

    def results(self, name, agent_id):
        self.calls.append(("results", name))
        return [Result("Should I also update the docs?", datetime(2026, 12, 4, 12, 5, tzinfo=UTC)),
                Result("I read the repo.", datetime(2026, 12, 4, 12, 0, tzinfo=UTC))]

    def diff(self, name, repo=None):
        return "### /home/sprite/wisp (against origin/main)\n+added line\n-removed line"

    def artifacts(self, name):
        return [Artifact("diff", "wisp", "/home/sprite/wisp"),
                Artifact("file", "wisp/app.py", "/home/sprite/wisp/app.py"),
                Artifact("image", "/tmp/home.png", "/tmp/home.png")]

    def read_text(self, name, path):
        return "print('hi')"

    def download(self, name, path):
        return b"PNG"

    def events(self, name, agent_id):
        return [Line("prompt", "fix tests"), Line("response", "done")]

    def checkpoints(self, name):
        return [Checkpoint("v2", "tests pass"), Checkpoint("v1")]

    def run_log(self, name):
        return "Cloning into 'wisp'..."

    def serve_log(self, name):
        return "listening on :8080"

    def evidence_log(self, name):
        return "3 passed"

    def shell(self, name):
        return BASH

    def desktop_url(self, name):
        self.calls.append(("desktop", name))
        return f"https://{name}.sprites.app"


def make_app(sprites, repos=None, settings=None):
    app = Wisp(sprites, settings or Settings(), poll_seconds=999)
    app.load_repos = lambda: setattr(app, "repos", repos or [])  # no gh in tests
    return app


async def press(step, app, pilot):
    """A step is a coroutine, a plain function of the app, a tuple of keys, or one key."""
    if iscoroutinefunction(step):
        await step(app, pilot)
    elif callable(step):
        step(app)
    else:
        await pilot.press(*(step if isinstance(step, tuple) else (step,)))


async def run(steps, inspect=lambda app: None, sprites=None, **options):
    sprites = sprites or FakeSprites()
    app = make_app(sprites, **options)
    async with app.run_test(size=(120, 36)) as pilot:
        await app.workers.wait_for_complete()
        await pilot.pause()
        for step in steps:
            await press(step, app, pilot)
            await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        return sprites, inspect(app)


def highlight(index):
    """Highlight the agent on this Home row, with focus on the list: 0 is running, 1 is cold."""
    async def step(app, pilot):
        agents = app.query_one("#agents")
        agents.focus()
        agents.highlighted = index
        await pilot.pause()
    return step


into_agent, into_sleeper = highlight(0), highlight(1)


def panel(app):
    """The highlighted agent's panel."""
    return app.query_one(Dashboard).panel()


def target(app):
    return app.query_one(Dashboard).target().box.id


def choose(field, value):
    def step(app):
        app.screen.query_one(f"#{field}", Select).value = value
    return step


def acted(sprites):
    """What changed on the sprites, leaving out reads."""
    return [call for call in sprites.calls if call[0] not in ("results", "desktop")]


def screen_name(app):
    return type(app.screen).__name__


def rows(app, selector, root=None):
    found = (root or app.screen).query_one(selector)
    return [str(found.get_option_at_index(i).prompt) for i in range(found.option_count)]


def footer(app):
    return {key for key, b in app.active_bindings.items() if b.binding.show and b.enabled}


# Home


async def test_home_lists_every_agent_with_what_it_is_doing():
    _, (cards, lines) = await run([], sprites=FakeSprites(IDLE), inspect=lambda app: (
        [str(app.query_one(f"#metric-{i}", Static).render()).split("\n")[0] for i in range(3)],
        rows(app, "#agents")))
    assert cards == ["0", "2", "1"]  # working, in inbox, sprites running
    assert lines[0].startswith("? asks  claude  fix tests  tacoda/wisp")
    assert lines[1].startswith("○ waiting, cold  claude  write docs")


async def test_polling_never_reads_a_sleeping_sprite():
    sprites, _ = await run([])
    assert sprites.calls == [("results", BOX)]


async def test_n_starts_an_agent_with_its_own_sprite():
    sprites, _ = await run(["n", tuple("tacoda/wisp"), "tab", tuple("opus"), "tab",
                            tuple("go"), "enter"])
    assert acted(sprites) == [("start_agent", Order(prompt="go", model="opus",
                                                    repo="tacoda/wisp"))]


async def test_the_form_reads_the_setup_script_the_config_names(tmp_path):
    script = tmp_path / "setup.sh"
    script.write_text("npm ci\n")
    sprites, _ = await run(["n", "tab", "tab", tuple("go"), "enter"],
                           settings=Settings(setup=str(script)))
    assert acted(sprites)[0][1].setup == "npm ci\n"


async def test_a_missing_setup_script_starts_nothing(tmp_path):
    sprites, _ = await run(["n", "tab", "tab", tuple("go"), "enter"],
                           settings=Settings(setup=str(tmp_path / "gone.sh")))
    assert acted(sprites) == []


async def test_picking_a_repo_fills_in_its_setup_script_and_serve_command(tmp_path):
    script = tmp_path / "claimdet.sh"
    script.write_text("bundle install\n")
    settings = Settings(serve="npm start",
                        per_repo={"ianparo/claimdet": {"setup": str(script), "serve": "bin/dev"}})
    sprites, _ = await run(["n", choose("repo", "ianparo/claimdet"), "tab", "tab",
                            tuple("go"), "enter"],
                           repos=["ianparo/claimdet", "tacoda/wisp"], settings=settings)
    order = acted(sprites)[0][1]
    assert (order.setup, order.serve) == ("bundle install\n", "bin/dev")


async def test_the_agent_form_needs_a_prompt_and_a_good_repo():
    sprites, _ = await run(["n", "tab", "tab", "enter", "escape",
                            "n", tuple("not a repo"), "tab", "tab", tuple("go"), "enter"])
    assert acted(sprites) == []


async def test_repo_comes_from_the_gh_list():
    sprites, _ = await run(["n", choose("repo", "tacoda/kiln"), "tab", "tab", tuple("go"),
                            "enter"], repos=["tacoda/wisp", "tacoda/kiln"])
    assert acted(sprites)[0][1].repo == "tacoda/kiln"


async def test_home_shows_inbox_keys_only_while_the_inbox_has_focus():
    def agents(app):
        app.query_one("#agents").focus()
    _, inbox_keys = await run([into_inbox], inspect=footer)
    _, keys = await run([agents], inspect=footer)
    assert {"y", "d", "p", "x", "n", "q"} <= inbox_keys
    assert {"n", "C", "q", "t", "s", "x", "c"} <= keys  # the highlighted agent's keys
    assert not {"y", "d", "r", "g"} & keys  # it's working, and refresh is gone


# The highlighted agent


async def test_home_is_the_only_screen_and_shows_the_highlighted_agents_panel():
    def look(app):
        app.seen = [screen_name(app), panel(app).target.box.id]
    _, seen = await run([into_sleeper, look], inspect=lambda app: app.seen + [panel(app).id])
    assert seen == ["Screen", OFF, f"agent-{OFF}"]


async def test_enter_goes_to_the_results_and_escape_back_to_the_agents():
    def where(app):
        app.seen = [app.focused.id]
    _, seen = await run([into_agent, "enter", where, "escape"],
                        inspect=lambda app: app.seen + [app.focused.id])
    assert seen == ["result-list", "agents"]


async def test_agent_keys_act_on_the_highlighted_agent_without_opening_it():
    sprites, _ = await run([into_sleeper, "p", tuple("hi"), "enter"])
    assert [(c[0], c[1], c[3]) for c in acted(sprites)] == [("prompt", OFF, "hi")]


async def test_a_working_agent_can_be_steered_and_stopped():
    sprites, keys = await run([into_agent, "t", tuple("this way"), "enter", "s"], inspect=footer)
    assert acted(sprites) == [("steer", BOX, BOX, "this way"), ("interrupt", BOX, BOX)]
    assert {"t", "s"} <= keys and not {"y", "d", "r"} & keys


async def test_y_d_p_r_answer_a_waiting_agent_with_a_new_turn():
    sprites, keys = await run([into_agent, "y", "d", tuple("too risky"), "enter", "p",
                               tuple("use v2"), "enter", "r"], sprites=FakeSprites(IDLE),
                              inspect=footer)
    assert [(call[0], call[3]) for call in acted(sprites)] == [
        ("prompt", "Approved. Go ahead."), ("prompt", "Denied. Don't do that. too risky"),
        ("prompt", "use v2"), ("prompt", "Continue where you left off.")]
    assert {"y", "d", "r"} <= keys and not {"t", "s"} & keys


async def test_messaging_a_sleeping_agent_sends_a_turn():
    async def say(app, pilot):
        panel(app).query_one(MessageBar).focus_input()
        await pilot.press(*"hello", "enter")
    sprites, _ = await run([into_sleeper, say])
    assert [(c[0], c[1], c[3]) for c in acted(sprites)] == [("prompt", OFF, "hello")]


async def test_results_list_every_reply_and_enter_shows_one():
    async def open_first(app, pilot):
        panel(app).query_one("#result-list").highlighted = 0
        await pilot.press("1", "enter")
        await pilot.pause()
    _, (lines, name) = await run(
        [into_agent, lambda app: setattr(app, "seen", rows(app, "#result-list", panel(app))),
         open_first],
        inspect=lambda app: (app.seen, screen_name(app)))
    assert lines[0].startswith("12:05  Should I also update the docs?")
    assert name == "ResultScreen"


async def test_the_message_bar_sends_or_steers_and_f8_interrupts():
    async def say(app, pilot):
        panel(app).query_one(MessageBar).focus_input()
        await pilot.press(*"more", "enter", "f8")
    sprites, _ = await run([into_agent, say])
    assert acted(sprites) == [("steer", BOX, BOX, "more"), ("interrupt", BOX, BOX)]


async def test_logs_show_the_conversation_and_the_run_log():
    async def logs(app, pilot):
        await pilot.press("l")
        await app.workers.wait_for_complete()
        await pilot.pause()
        log = panel(app).query_one("#log-view", RichLog)
        app.seen = "\n".join(line.text for line in log.lines)
    _, text = await run([into_sleeper, logs], inspect=lambda app: app.seen)
    assert "› fix tests" in text and "done" in text
    assert "Setup and stderr" in text and "Cloning into 'wisp'" in text
    assert "Served on port 8080" in text and "listening on :8080" in text
    assert "Evidence" in text and "3 passed" in text


async def test_artifacts_hold_only_what_the_agent_made():
    async def look(app, pilot):
        from wisp.artifacts_pane import ArtifactsPane
        await pilot.press("v")
        await app.workers.wait_for_complete()
        await pilot.pause()
        pane = panel(app).query_one(ArtifactsPane)
        app.seen = [[(a.kind, a.title) for a in pane.items]]
        pane.query_one("OptionList").highlighted = 1
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen.append("\n".join(line.text for line in pane.query_one(RichLog).lines))
    _, (kinds, file) = await run([into_sleeper, look], inspect=lambda app: app.seen)
    assert kinds == [("diff", "wisp"), ("file", "wisp/app.py"), ("image", "/tmp/home.png")]
    assert "print('hi')" in file


async def test_highlighting_a_sleeping_agent_does_not_read_its_sprite():
    sprites, _ = await run([into_sleeper])
    assert [c for c in sprites.calls if c[1] == OFF] == []


async def test_x_closes_the_agent_and_destroys_its_sprite_after_confirming():
    sprites, _ = await run([into_agent, "x", "enter", "x", "n", "x", "escape", "x", "y"])
    assert acted(sprites) == [("delete", BOX)]


async def test_a_panel_goes_once_its_sprite_leaves_the_list():
    def gone(app):
        app.sprites.boxes = lambda: FakeSprites.boxes(app.sprites)[1:]
        app.reload()
    _, left = await run([into_agent, gone],
                        inspect=lambda app: [p.id for p in app.query("AgentPanel")])
    assert f"agent-{BOX}" not in left


async def test_close_names_unpushed_changes_and_the_button_closes_it():
    async def look(app, pilot):
        await pilot.press("x")
        await app.workers.wait_for_complete()
        await pilot.pause()
        label = app.screen.query_one("Label")
        app.seen = str(label.render()), label.size.width, label.parent.content_region.width
        await pilot.click("#yes")
        await pilot.pause()
    sprites, (question, width, room) = await run([into_agent, look],
                                                 inspect=lambda app: app.seen)
    assert "Unpushed changes in: wisp." in question and acted(sprites) == [("delete", BOX)]
    assert width <= room  # the question wraps inside the dialog instead of being cut off


def into_inbox(app):
    app.query_one("#inbox").focus()


async def test_the_inbox_sits_on_top_of_home_and_counts_on_its_card():
    def look(app):
        app.seen = rows(app, "#inbox"), str(app.query_one("#metric-1").render())
    _, (items, card) = await run([look], inspect=lambda app: app.seen)
    assert items == [f"○ waiting  {OFF}  write docs"]
    assert card.startswith("1") and "in inbox" in card


async def test_y_on_an_inbox_item_approves_that_agent():
    sprites, _ = await run([into_inbox, "y"])
    assert [(c[0], c[1], c[3]) for c in acted(sprites)] == [("prompt", OFF, "Approved. Go ahead.")]


async def test_d_and_p_on_an_inbox_item_answer_that_agent():
    sprites, _ = await run([into_inbox, "d", tuple("no"), "enter", "p", tuple("try v2"),
                            "enter"])
    assert [call[3] for call in acted(sprites)] == ["Denied. Don't do that. no", "try v2"]


async def test_x_dismisses_an_item_and_it_stays_dismissed(tmp_path):
    from wisp.inbox import load_dismissed
    _, shown = await run([into_inbox, "x"], inspect=lambda app: app.query_one("#inbox").display)
    assert shown is False and len(load_dismissed(tmp_path / "inbox.json")) == 1
    _, again = await run([], inspect=lambda app: app.query_one("#inbox").display)
    assert again is False


async def test_enter_on_an_inbox_item_opens_its_agent():
    _, found = await run([into_inbox, "enter"], inspect=target)
    assert found == OFF


async def test_right_bracket_opens_the_next_agent_with_an_inbox_item():
    _, found = await run([into_agent, "right_square_bracket"], inspect=target)
    assert found == OFF


async def test_the_shell_survives_looking_at_another_agent():
    async def check(app, pilot):
        await pilot.pause(0.5)
        app.seen = [isinstance(app.focused, Console)]
        await pilot.press("ctrl+right_square_bracket", "escape")
        await into_sleeper(app, pilot)
        app.seen.append(target(app))
        await into_agent(app, pilot)
        await pilot.press("c")
        await pilot.pause()
        app.seen.append(isinstance(app.focused, Console))
    _, seen = await run([into_agent, "c", check], inspect=lambda app: app.seen)
    assert seen == [True, OFF, True]


async def test_the_shell_runs_what_the_seam_gives_for_that_sprite(monkeypatch):
    monkeypatch.setattr("wisp.agent_view.AgentPanel.attach",
                        lambda self, console: setattr(self.app, "argv", console.argv))
    sprites = FakeSprites()
    sprites.shell = lambda name: ["sprite", "console", "-s", name]
    _, argv = await run([into_sleeper, "c"], sprites=sprites, inspect=lambda app: app.argv)
    assert argv == ["sprite", "console", "-s", OFF]


async def test_o_opens_the_sprites_url_for_uat(monkeypatch):
    opened = []
    monkeypatch.setattr("wisp.app.webbrowser.open", opened.append)
    sprites, _ = await run([into_sleeper, "o"])
    assert ("desktop", OFF) in sprites.calls and opened == [f"https://{OFF}.sprites.app"]


async def test_the_palette_opens_the_sprites_url(monkeypatch):
    opened = []
    monkeypatch.setattr("wisp.app.webbrowser.open", opened.append)
    await run([into_agent, lambda app: None, find_step("open url")])
    assert opened == [f"https://{BOX}.sprites.app"]


async def test_S_lists_checkpoints_n_saves_one_and_enter_restores_after_confirming():
    def look(app):
        app.seen = app.focused.id, rows(app, "#checkpoint-list", panel(app))
    sprites, (focused, listed) = await run(
        [into_agent, "S", look, "n", tuple("before"), "enter", "enter", "y"],
        inspect=lambda app: app.seen)
    assert focused == "checkpoint-list" and listed[0].startswith("◆ v2  tests pass")
    assert acted(sprites) == [("save_checkpoint", BOX, "before"),
                              ("restore_checkpoint", BOX, "v2")]


async def test_a_restore_needs_a_yes():
    sprites, _ = await run([into_agent, "S", "enter", "n"])
    assert acted(sprites) == []


async def test_u_serves_the_project_with_the_agents_command_or_the_configs():
    sprites, _ = await run([into_agent, "u"], settings=Settings(serve="npm start"))
    assert acted(sprites) == [("serve", BOX, "npm start")]
    labelled = FakeSprites()
    labelled.boxes = lambda: [Box(BOX, BOX, "running", live=True,
                                  labels={**LABELS, "wisp/serve": "bin/dev"})]
    sprites, _ = await run([into_agent, "u"], sprites=labelled, settings=Settings(serve="x"))
    assert acted(sprites) == [("serve", BOX, "bin/dev")]


async def test_u_without_a_serve_command_starts_nothing():
    sprites, _ = await run([into_agent, "u"])
    assert acted(sprites) == []


async def test_D_downloads_the_highlighted_artifact(tmp_path):

    async def download(app, pilot):
        await pilot.press("v")
        await app.workers.wait_for_complete()
        panel(app).query_one("ArtifactsPane OptionList").highlighted = 1
        await pilot.press("D")
        await app.workers.wait_for_complete()
        panel(app).query_one("ArtifactsPane OptionList").highlighted = 0
        await pilot.press("D")
    await run([into_agent, download])
    saved = tmp_path / "downloads" / BOX
    assert (saved / "wisp/app.py").read_bytes() == b"PNG"  # the fake's download
    assert (saved / "wisp.diff").read_text().startswith("### /home/sprite/wisp")


async def test_e_records_evidence_with_the_configs_command():
    sprites = FakeSprites()
    sprites.evidence = lambda name, command: sprites.calls.append(("evidence", name, command)) or 0
    await run([into_agent, "e"], sprites=sprites,
              settings=Settings(per_repo={"tacoda/wisp": {"evidence": "npx playwright test"}}))
    assert ("evidence", BOX, "npx playwright test") in sprites.calls


async def test_e_without_an_evidence_command_records_nothing():
    sprites, _ = await run([into_agent, "e"])
    assert acted(sprites) == []


async def test_C_copies_what_the_screen_shows(monkeypatch):
    copied = []
    monkeypatch.setattr(Wisp, "copy_to_clipboard", lambda self, text: copied.append(text))
    monkeypatch.setattr("wisp.app.shutil.which", lambda name: None)

    async def reply(app, pilot):
        await pilot.press("1")
        panel(app).query_one("#result-list").highlighted = 1
        await pilot.press("C", "enter")
        await pilot.pause()
    await run(["C", into_agent, reply, "C"])
    assert copied == [BOX, "I read the repo.", "I read the repo."]


# Search


async def find(app, pilot, query):
    await pilot.press("slash")
    await pilot.pause()
    await pilot.press(*query)
    await pilot.pause(0.3)
    await pilot.press("enter")
    await pilot.pause()


def find_step(query):
    async def step(app, pilot):
        await find(app, pilot, query)
        await app.workers.wait_for_complete()
    return step


async def test_search_opens_an_agent():
    async def agent(app, pilot):
        await find(app, pilot, "write docs")
        app.seen = [screen_name(app), target(app)]
    _, seen = await run([agent], inspect=lambda app: app.seen)
    assert seen == ["Screen", OFF]


async def test_search_offers_a_console_for_every_agent():
    _, texts = await run([], inspect=lambda app: [text for text, _, _ in app.entries()])
    assert f"console {BOX}" in texts and f"console {OFF}" in texts


async def test_the_palette_offers_the_agent_commands_that_fit():
    def names(app):
        return [text for text, _, _ in app.entries()]
    _, working = await run([into_agent], inspect=names)
    _, waiting = await run([into_agent], sprites=FakeSprites(IDLE), inspect=names)
    assert "new agent" in working and "refresh" not in working
    assert {"steer", "stop", "feedback", "console", "logs", "destroy"} <= set(working)
    assert "approve" not in working
    assert {"approve", "deny", "continue"} <= set(waiting) and "steer" not in waiting


async def test_a_palette_command_runs_on_the_agent():
    async def stop(app, pilot):
        await find(app, pilot, "stop")
    sprites, _ = await run([into_agent, stop])
    assert acted(sprites) == [("interrupt", BOX, BOX)]
