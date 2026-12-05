"""What the app tests share: a fake Sprites, a runner, and small steps."""

from datetime import UTC, datetime
from inspect import iscoroutinefunction

from textual.widgets import Select

from wisp.app import Wisp
from wisp.config import Settings
from wisp.core import Agent, Artifact, Box, Line, Result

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
                Box(OFF, OFF, "cold", live=False, labels={**LABELS, "wisp/task": "write docs"})]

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
        self.calls.append(("artifacts", name))
        return [Artifact("diff", "wisp", "/home/sprite/wisp"),
                Artifact("file", "wisp/app.py", "/home/sprite/wisp/app.py"),
                Artifact("image", "/tmp/home.png", "/tmp/home.png")]

    def read_text(self, name, path):
        return "print('hi')"

    def download(self, name, path):
        return b"PNG"

    def events(self, name, agent_id, outputs=False):
        self.calls.append(("events", name))
        output = [("e5", Line("tool", "⚙ Bash · ls\n  │ README.md"))] if outputs else []
        return [("e1", Line("prompt", "fix tests")), ("e2", Line("response", "done")), *output]

    def follow(self, name, agent_id, outputs=False):
        """The polled log: a reply growing, a tool call, then its output arriving."""
        yield "e3", Line("response", "Look"), ()
        yield "e3", Line("response", "Looking at it"), ()
        yield "e4", Line("tool", "⚙ Bash · ls"), ()
        output = "\n  │ README.md" if outputs else ""
        yield "e4", Line("tool", f"⚙ Bash · ls{output}"), ()

    def sprite_log(self, name):
        return "setup and stderr\nCloning into 'wisp'...\nserve\n"

    def shell(self, name):
        return BASH

    def desktop_url(self, name):
        self.calls.append(("desktop", name))
        return f"https://{name}-bvlie.sprites.app/"

    def serve(self, name, command, port):
        self.calls.append(("serve", name, command, port))
        return f"https://{name}-bvlie.sprites.app/"


READS = {"results", "events", "artifacts", "desktop"}


def make_app(sprites, repos=None, settings=None):
    app = Wisp(sprites, settings or Settings(), poll_seconds=999)
    # No gh in tests: repos=None stands for gh failing, which leaves a free-text field.
    app.load_repos = lambda: setattr(app, "repos", repos)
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


def open_row(index):
    """Open the agent on this Home row: 0 is running, 1 is cold."""
    async def step(app, pilot):
        app.query_one("#agents").highlighted = index
        app.query_one("#agents").focus()
        await pilot.press("enter")
        await pilot.pause()
    return step


into_agent, into_sleeper = open_row(0), open_row(1)


def choose(field, value):
    def step(app):
        app.screen.query_one(f"#{field}", Select).value = value
    return step


def acted(sprites):
    """What changed on the sprites, leaving out reads."""
    return [call for call in sprites.calls if call[0] not in READS]


def reads_of(sprites, name):
    """Every read that would start this sprite."""
    return [call for call in sprites.calls if call[0] in READS and call[1] == name]


def screen_name(app):
    return type(app.screen).__name__


def rows(app, selector):
    panel = app.screen.query_one(selector)
    return [str(panel.get_option_at_index(i).prompt) for i in range(panel.option_count)]


def footer(app):
    return {key for key, b in app.active_bindings.items() if b.binding.show and b.enabled}


def focused(app):
    return app.focused.id if app.focused else None


def opened_urls(monkeypatch):
    opened = []
    monkeypatch.setattr("wisp.app.webbrowser.open", opened.append)
    return opened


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
