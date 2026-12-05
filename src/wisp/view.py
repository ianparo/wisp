"""What the screens show: a pick (a sprite and its agent) and its labels."""

from dataclasses import dataclass

from rich.text import Text

from wisp.core import Agent, Box, Line

LINE_STYLE = {"prompt": ("› ", "bold cyan"), "steer": ("» ", "bold yellow"),
              "error": ("› ", "bold red")}
TEXT_STYLE = {"info": "dim", "tool": "dim cyan", "error": "red"}
STATE_STYLE = {"running": "green", "warm": "yellow", "cold": "dim"}


@dataclass(frozen=True)
class Pick:
    """A sprite and its agent (None when it has none yet)."""

    box: Box
    agent: Agent | None = None

    @property
    def key(self) -> tuple[str, str | None]:
        return (self.box.id, self.agent and self.agent.id)

    @property
    def idle(self) -> bool:
        """It has an agent, and that agent's turn is over."""
        return self.agent is not None and not self.agent.running

    @property
    def finished(self) -> bool:
        """Its turn is over and its sprite still runs, so reading it starts nothing."""
        return self.idle and self.box.live



def box_label(box: Box) -> Text:
    style = STATE_STYLE.get(box.state, "dim")
    return Text.assemble(("■ ", style), box.name, (f"  {box.state}", style))


def agent_label(agent: Agent) -> Text:
    dot = ("● ", "cyan") if agent.running else ("○ ", "dim")
    preview = agent.preview or "(no prompt yet)"
    return Text.assemble(dot, (agent.harness or "agent", "bold"), "  ", (preview, "dim"))


def search_text(pick: Pick) -> str:
    if pick.agent:
        harness = pick.agent.harness or "agent"
        return f"agent {harness}: {pick.agent.preview} · {pick.box.name}"
    return f"sprite {pick.box.name} · {pick.box.state}"


def render_line(line: Line) -> Text:
    if line.kind in LINE_STYLE:
        return Text.assemble(LINE_STYLE[line.kind], (line.text, TEXT_STYLE.get(line.kind, "")))
    return Text(line.text, style=TEXT_STYLE.get(line.kind, ""))
