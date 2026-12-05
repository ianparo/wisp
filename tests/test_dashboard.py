from datetime import UTC, datetime, timedelta

from wisp.core import Agent, Box, Result
from wisp.dashboard import agent_row, metrics, result_rows, status
from wisp.view import Pick

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
UP = Box("b1", "agent-fix", "ready", live=True, labels={"wisp/repo": "tacoda/wisp"})
ASLEEP = Box("b2", "agent-docs", "cold", live=False)


def agent(running, reply=""):
    results = (Result(reply, NOW),) if reply else ()
    return Agent("a1", "claude", None, running=running, preview="Fix the test", results=results)


def test_metrics_count_working_inbox_and_awake():
    fleet = [Pick(Box("b1", "x", "running", live=True), agent(True)),
             Pick(ASLEEP, agent(False)), Pick(Box("b3", "y", "cold", live=False))]
    assert metrics(fleet, inbox=2) == [("agents working", "1"), ("in inbox", "2"),
                                       ("sprites awake", "1")]


def test_status_says_the_most_urgent_thing():
    broken = Box("b1", "x", "error", live=False, issue="error: boom")
    assert status(Pick(broken, agent(True)), NOW).plain == "▲ error: boom"
    assert status(Pick(UP, agent(True)), NOW).plain == "● working"
    assert status(Pick(UP, agent(False, "Ship it?")), NOW).plain == "? asks"
    assert status(Pick(UP, agent(False, "Done.")), NOW).plain == "○ waiting"
    assert status(Pick(ASLEEP, agent(False)), NOW).plain == "○ waiting, asleep"
    assert status(Pick(ASLEEP, agent(False, "Ship it?")), NOW).plain == "? asks, asleep"
    assert status(Pick(ASLEEP), NOW).plain == "■ cold, no agent"


def test_an_agent_row_shows_status_harness_task_and_repo():
    assert agent_row(Pick(UP, agent(True)), NOW).plain == (
        "● working  claude  Fix the test  tacoda/wisp")


def test_result_rows_are_newest_first():
    many = Agent("a1", "claude", None, False, results=(
        Result("first", NOW), Result("second", NOW + timedelta(minutes=1))))
    rows = result_rows(Pick(UP, many))
    assert [text for _, text in rows] == ["second", "first"]
    assert rows[0][0].plain == "12:01  second"


def test_an_agents_info_line_names_its_model_repo_and_sprite():
    from wisp.agent_view import info
    box = Box("b1", "wisp-fix", "running", live=True, labels={"wisp/repo": "tacoda/wisp"})
    line = info(Pick(box, Agent("b1", "claude", "opus", running=True))).plain
    assert line == "● working  claude  model opus  tacoda/wisp  sprite wisp-fix (running)"


def test_an_inbox_row_shows_age_kind_agent_and_what_it_said():
    from wisp.dashboard import inbox_row
    from wisp.inbox import Item
    item = Item("k", "asks", "Ship it?", "b1", NOW)
    assert inbox_row(item, {"b1": "agent-fix"}).plain == "12:00  ? asks  agent-fix  Ship it?"
    assert inbox_row(Item("k", "waiting", "Done."), {}).plain == "○ waiting  Done."
