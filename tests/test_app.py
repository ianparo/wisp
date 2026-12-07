"""Home, the highlighted agent, and the palette."""

from app_helpers import (
    BOX,
    IDLE,
    OFF,
    FakeSprites,
    acted,
    choose,
    find,
    find_step,
    focused,
    footer,
    into_agent,
    into_sleeper,
    opened_urls,
    reads_of,
    rows,
    run,
    screen_name,
)
from textual.widgets import RichLog, Select

from wisp.app import Wisp
from wisp.config import RepoCommands, Settings
from wisp.console import Console
from wisp.core import Line, Order

# Home


async def test_home_lists_every_agent_with_what_it_is_doing():
    _, (title, lines) = await run([], sprites=FakeSprites(IDLE), inspect=lambda app: (
        app.query_one("#agents").border_title, rows(app, "#agents")))
    assert title.startswith("Agents · 0 working")
    assert lines[0].startswith("? needs you  claude\nfix tests")
    assert lines[1].startswith("✓ done, cold") and "\nwrite docs" in lines[1]


async def test_polling_never_reads_a_sprite_that_isnt_running():
    sprites, _ = await run([])
    assert reads_of(sprites, OFF) == []


async def test_n_starts_an_agent_with_its_own_sprite():
    sprites, _ = await run(["n", tuple("tacoda/wisp"), "tab", tuple("opus"), "tab",
                            tuple("go"), "enter"])
    assert acted(sprites) == [("start_agent", Order(prompt="go", model="opus",
                                                    repo="tacoda/wisp"))]


async def test_a_new_agent_gets_your_tools_setup_and_its_repos_setup_command():
    settings = Settings(setup="claude plugin install caveman@tacoda",
                        repo={"tacoda/kiln": RepoCommands("make setup")})
    sprites, _ = await run(["n", choose("repo", "tacoda/kiln"), "tab", "tab", tuple("go"),
                            "enter"], repos=["tacoda/wisp", "tacoda/kiln"], settings=settings)
    order = acted(sprites)[0][1]
    assert (order.tools, order.setup) == ("claude plugin install caveman@tacoda", "make setup")


async def test_the_repo_list_starts_on_none_and_fills_in_when_gh_answers():
    def late(app):
        app.repos = []  # still loading when the form opens
    def arrive(app):
        app.repos_loaded(["tacoda/wisp", "tacoda/kiln"])
    def look(app):
        field = app.screen.query_one("#repo", Select)
        app.seen = field.value, [str(prompt) for prompt, _ in field._options]
    sprites, (value, offered) = await run(
        [late, "n", arrive, look, "tab", "tab", tuple("go"), "enter"],
        inspect=lambda app: app.seen)
    assert value == "" and offered[0] == "none" and "kiln · tacoda" in offered
    assert acted(sprites)[0][1].repo == ""  # none stays the default


async def test_the_agent_form_needs_a_prompt_and_a_good_repo():
    sprites, _ = await run(["n", "tab", "tab", "enter", "escape",
                            "n", tuple("not a repo"), "tab", "tab", tuple("go"), "enter"])
    assert acted(sprites) == []


async def test_enter_moves_into_the_agents_results_and_escape_back_to_the_list():
    _, seen = await run([into_agent, lambda app: setattr(app, "seen", [focused(app)]),
                         "escape"], inspect=lambda app: app.seen + [focused(app)])
    assert seen == ["result-list", "agents"]


async def test_the_details_follow_the_agent_list_cursor():
    def down(app):
        app.query_one("#agents").focus()
    async def move(app, pilot):
        await pilot.press("down")
        app.seen = app.details.target.box.id
    _, target = await run([down, move], inspect=lambda app: app.seen)
    assert target == OFF


async def test_t_steers_a_working_agent_in_a_dialog_and_i_interrupts_it():
    sprites, keys = await run([into_agent, "t", tuple("this way"), "enter", "i"],
                              inspect=footer)
    assert acted(sprites) == [("steer", BOX, BOX, "this way"), ("interrupt", BOX, BOX)]
    assert {"p", "t", "i"} <= keys and not {"y", "d", "r", "b", "S", "W"} & keys


async def test_p_prompts_in_a_dialog():
    def dialog(app):
        app.seen = screen_name(app)
    sprites, (name, keys) = await run([into_agent, "p", dialog, tuple("use v2"), "enter"],
                                      sprites=FakeSprites(IDLE),
                                      inspect=lambda app: (app.seen, footer(app)))
    assert name == "Ask" and [call[3] for call in acted(sprites)] == ["use v2"]
    assert not {"i", "t"} & keys  # nothing running to interrupt or steer


async def test_prompting_a_cold_agent_sends_the_turn_straight_away():
    sprites, _ = await run([into_sleeper, "p", tuple("hello"), "enter"])
    assert [(c[0], c[1], c[3]) for c in acted(sprites)] == [("prompt", OFF, "hello")]


async def test_with_nothing_highlighted_the_right_pane_says_what_to_do():
    class Empty(FakeSprites):
        def boxes(self):
            return []
    _, (text, tabs) = await run([], sprites=Empty(), inspect=lambda app: (
        str(app.query_one("#agent-info").render()), app.query_one("#tabs").display))
    assert text == "Start an agent with n, or select one in Agents."
    assert tabs is False


async def test_results_list_every_reply_and_enter_shows_one():
    async def open_first(app, pilot):
        app.screen.query_one("#result-list").highlighted = 0
        await pilot.press("enter")
        await pilot.pause()
    _, (lines, name) = await run(
        [into_agent, lambda app: setattr(app, "seen", rows(app, "#result-list")), open_first],
        inspect=lambda app: (app.seen, screen_name(app)))
    assert lines[0].startswith("12:05  Should I also update the docs?")
    assert name == "ResultScreen"


async def test_the_transcript_of_a_cold_agent_reads_its_log_and_follows_nothing():
    async def look(app, pilot):
        await pilot.press("w")
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen = app.details.query_one("#transcript-view").text
    _, transcript = await run([into_sleeper, look], inspect=lambda app: app.seen)
    assert "fix tests" in transcript and "done" in transcript
    assert "Looking at it" not in transcript  # no follow for a sprite that isn't running


async def test_the_transcript_follows_a_running_agent_and_redraws_what_changes():
    async def watch(app, pilot):
        await pilot.press("w")
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen = app.details.copy_text()
    _, text = await run([into_agent, watch], inspect=lambda app: app.seen)
    assert "fix tests" in text and "done" in text
    assert text.count("Looking at it") == 1 and "Look\n" not in text
    assert text.count("⚙ Bash · ls") == 1 and "README.md" not in text


async def test_a_dropped_connection_while_following_shows_an_error_and_keeps_running():
    from sprites.exceptions import NetworkError

    class Dropping(FakeSprites):
        def follow(self, name, agent_id, outputs=False):
            yield "e3", Line("response", "Looking at it"), ()
            raise NetworkError("WebSocket closed before receiving command exit status")

    async def watch(app, pilot):
        await pilot.press("w")
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen = app.details.copy_text()
    _, text = await run([into_agent, watch], inspect=lambda app: app.seen, sprites=Dropping())
    assert "Looking at it" in text and "WebSocket closed" in text


async def test_a_failed_read_keeps_the_last_agent_and_its_results():
    from sprites.exceptions import NetworkError

    class Flaky(FakeSprites):
        failing = False

        def agent_of(self, box):
            if self.failing and box.live:
                raise NetworkError("WebSocket closed")
            return super().agent_of(box)

    sprites = Flaky()

    async def drop(app, pilot):
        sprites.failing = True
        app.reload()
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen = (app.details.target.agent is not None, len(app.details.replies))
    _, (has_agent, replies) = await run([drop], inspect=lambda app: app.seen, sprites=sprites)
    assert has_agent and replies == 2


async def test_a_refresh_with_the_same_results_leaves_the_list_alone(monkeypatch):
    from textual.widgets import OptionList
    cleared = []
    real = OptionList.clear_options
    monkeypatch.setattr(OptionList, "clear_options",
                        lambda self: cleared.append(self.id) or real(self))

    async def refresh(app, pilot):
        cleared.clear()
        app.reload()
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen = cleared.count("result-list")
    _, count = await run([refresh], inspect=lambda app: app.seen)
    assert count == 0


async def test_artifacts_hold_only_what_the_agent_made():
    async def look(app, pilot):
        from wisp.artifacts_pane import ArtifactsPane
        await pilot.press("v")
        await app.workers.wait_for_complete()
        await pilot.pause()
        pane = app.screen.query_one(ArtifactsPane)
        app.seen = [[(a.kind, a.title) for a in pane.items]]
        pane.query_one("OptionList").highlighted = 1
        await app.workers.wait_for_complete()
        await pilot.pause()
        app.seen.append("\n".join(line.text for line in pane.query_one(RichLog).lines))
    _, (kinds, file) = await run([into_sleeper, look], inspect=lambda app: app.seen)
    assert kinds == [("diff", "wisp"), ("file", "wisp/app.py"), ("image", "/tmp/home.png")]
    assert "print('hi')" in file


async def test_opening_a_cold_agent_does_not_read_its_sprite():
    sprites, _ = await run([into_sleeper])
    assert reads_of(sprites, OFF) == []


async def test_x_destroys_the_agents_sprite_after_confirming():
    sprites, name = await run([into_agent, "x", "enter", "x", "n", "x", "escape", "x", "y"],
                              inspect=screen_name)
    assert acted(sprites) == [("delete", BOX)] and name == "Screen"


async def test_destroy_names_unpushed_changes_and_the_button_destroys_it():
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


async def test_s_on_the_artifacts_tab_saves_the_highlighted_artifact(tmp_path):
    async def save(app, pilot, index):
        from wisp.artifacts_pane import ArtifactsPane
        pane = app.query_one(ArtifactsPane)
        pane.query_one("OptionList").highlighted = index
        pane.focus_list()
        await pilot.press("s")
        await app.workers.wait_for_complete()
    async def save_diff_and_file(app, pilot):
        await pilot.press("v")
        await app.workers.wait_for_complete()
        await save(app, pilot, 0)
        await save(app, pilot, 1)
    await run([into_agent, save_diff_and_file])
    saved = tmp_path / "downloads"
    assert (saved / "wisp.diff").read_text().startswith("### /home/sprite/wisp")
    assert (saved / "app.py").read_bytes() == b"PNG"


async def test_u_serves_the_repo_for_uat_and_shows_its_url():
    settings = Settings(repo={"tacoda/wisp": RepoCommands(serve="make serve", port=8000)})
    def look(app):
        app.seen = screen_name(app), app.screen.copy_text()
    sprites, (name, text) = await run([into_agent, "u", look], settings=settings,
                                      inspect=lambda app: app.seen)
    assert acted(sprites) == [("serve", BOX, "make serve", 8000)]
    assert name == "ResultScreen" and f"https://{BOX}-bvlie.sprites.app/" in text
    assert "Sprites login" in text  # private unless public_url is on


async def test_u_without_a_serve_command_says_what_to_add():
    sprites, _ = await run([into_agent, "u"])
    assert acted(sprites) == []


async def test_the_console_survives_moving_away_and_back():
    async def check(app, pilot):
        await pilot.pause(0.5)
        app.seen = [isinstance(app.focused, Console)]
        await pilot.press("ctrl+right_square_bracket", "escape")
        await pilot.pause()
        app.seen.append(screen_name(app))
        await into_agent(app, pilot)
        await pilot.press("c")
        await pilot.pause()
        app.seen.append(isinstance(app.focused, Console))
    _, seen = await run([into_agent, "c", check], inspect=lambda app: app.seen)
    assert seen == [True, "Screen", True]


async def test_the_console_runs_what_the_seam_gives_for_that_sprite(monkeypatch):
    monkeypatch.setattr("wisp.agent_view.AgentDetails.attach",
                        lambda self, box_id, console: setattr(self.app, "argv", console.argv))
    sprites = FakeSprites()
    sprites.shell = lambda name: ["fly", "sprites", "console", "-s", name, "-o", "dev-parento"]
    _, argv = await run([into_sleeper, "c"], sprites=sprites, inspect=lambda app: app.argv)
    assert argv == ["fly", "sprites", "console", "-s", OFF, "-o", "dev-parento"]


async def test_o_opens_the_sprites_url(monkeypatch):
    opened = opened_urls(monkeypatch)
    sprites, _ = await run([into_sleeper, "o"])
    assert ("desktop", OFF) in sprites.calls and opened == [f"https://{OFF}-bvlie.sprites.app/"]


async def test_the_palette_opens_the_sprites_url(monkeypatch):
    opened = opened_urls(monkeypatch)
    await run([into_agent, lambda app: None, find_step("open url")])
    assert opened == [f"https://{BOX}-bvlie.sprites.app/"]


async def test_C_copies_what_the_screen_shows(monkeypatch):
    copied = []
    monkeypatch.setattr(Wisp, "copy_to_clipboard", lambda self, text: copied.append(text))
    monkeypatch.setattr("wisp.app.shutil.which", lambda name: None)

    async def reply(app, pilot):
        app.screen.query_one("#result-list").highlighted = 1
        await pilot.press("C", "enter")
        await pilot.pause()
    await run(["C", into_agent, reply, "C"])
    assert copied == [BOX, "I read the repo.", "I read the repo."]


# The palette


async def test_search_opens_an_agent():
    async def agent(app, pilot):
        await find(app, pilot, "write docs")
        app.seen = [screen_name(app), app.details.target.box.id, focused(app)]
    _, seen = await run([agent], inspect=lambda app: app.seen)
    assert seen == ["Screen", OFF, "result-list"]


async def test_search_offers_a_console_for_every_agent():
    _, texts = await run([], inspect=lambda app: [text for text, _, _ in app.entries()])
    assert f"console {BOX}" in texts and f"console {OFF}" in texts


async def test_the_palette_offers_the_agent_commands_that_fit():
    def names(app):
        return [text for text, _, _ in app.entries()]
    _, working = await run([into_agent], inspect=names)
    _, waiting = await run([into_agent], sprites=FakeSprites(IDLE), inspect=names)
    assert "new agent" in working
    assert {"interrupt", "steer", "prompt", "console", "transcript", "destroy"} <= set(working)
    assert "prompt" in waiting and not {"interrupt", "steer"} & set(waiting)
    assert not {"checkpoint", "checkpoints", "snapshot", "webhooks"} & set(working)


async def test_a_palette_command_runs_on_the_agent():
    async def stop(app, pilot):
        await find(app, pilot, "interrupt")
    sprites, _ = await run([into_agent, stop])
    assert acted(sprites) == [("interrupt", BOX, BOX)]


async def test_the_palette_holds_only_wisps_commands():
    from textual.command import CommandList

    async def search(app, pilot):
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"theme")
        await pilot.pause(0.3)
        found = app.screen.query_one(CommandList)
        app.seen = [str(found.get_option_at_index(i).prompt) for i in range(found.option_count)]
    _, hits = await run([into_agent, search], inspect=lambda app: app.seen)
    assert not any("theme" in hit.lower() for hit in hits)


# Logs


async def test_an_agents_logs_are_saved_when_its_turn_is_over(tmp_path):
    await run([], sprites=FakeSprites(IDLE))
    folder = tmp_path / "logs" / BOX
    assert "README.md" in (folder / "agent.log").read_text()  # tool output is in it
    assert "Cloning into 'wisp'" in (folder / "sprite.log").read_text()
    assert not (tmp_path / "logs" / OFF).exists()  # a cold sprite isn't read for them


async def test_logs_are_saved_before_a_sprite_is_destroyed(tmp_path):
    sprites, _ = await run([into_agent, "x", "y"])
    assert ("delete", BOX) in acted(sprites)
    assert (tmp_path / "logs" / BOX / "agent.log").exists()


async def test_the_theme_is_rose_pine_moon():
    _, theme = await run([], inspect=lambda app: app.theme)
    assert theme == "rose-pine-moon"
