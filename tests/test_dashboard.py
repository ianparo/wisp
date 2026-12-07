from datetime import UTC, datetime, timedelta

from wisp.core import Agent, Box, Result
from wisp.dashboard import agent_row, agents_title, fit, result_rows, status
from wisp.view import Pick

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
UP = Box("b1", "wisp-fix", "running", live=True, labels={"wisp/repo": "tacoda/wisp"})
COLD = Box("b2", "wisp-docs", "cold", live=False)


def agent(running, reply=""):
    results = (Result(reply, NOW),) if reply else ()
    return Agent("a1", "claude", None, running=running, preview="Fix the test", results=results)


def test_the_agents_title_carries_the_number_working():
    fleet = [Pick(UP, agent(True)), Pick(COLD, agent(False)), Pick(Box("b3", "y", "warm", False))]
    assert agents_title(fleet) == "Agents · 1 working · n starts one"
    assert agents_title([]) == "Agents · 0 working · n starts one"


def test_status_makes_done_and_needs_you_obvious():
    assert status(Pick(UP, agent(True)), NOW).plain == "● working"
    assert status(Pick(UP, agent(False, "Ship it?")), NOW).plain == "? needs you"
    assert status(Pick(UP, agent(False, "Done.")), NOW).plain == "✓ done"
    assert status(Pick(COLD, agent(False)), NOW).plain == "✓ done, cold"
    assert status(Pick(COLD, agent(False, "Ship it?")), NOW).plain == "? needs you, cold"
    assert status(Pick(COLD), NOW).plain == "■ no agent"


def test_status_shows_setup_before_the_first_turn():
    setting_up = Box("b1", "wisp-fix", "running", live=True, labels={"wisp/setup": "running"})
    failed = Box("b1", "wisp-fix", "running", live=True, labels={"wisp/setup": "failed"})
    assert status(Pick(setting_up, agent(False)), NOW).plain == "◌ setting up"
    assert status(Pick(failed, agent(False)), NOW).plain == "✗ setup failed"


def test_an_agent_row_shows_status_harness_task_and_repo():
    assert agent_row(Pick(UP, agent(True)), NOW).plain == (
        "● working  claude\nFix the test  tacoda/wisp")


def test_result_rows_are_newest_first():
    many = Agent("a1", "claude", None, False, results=(
        Result("first", NOW), Result("second", NOW + timedelta(minutes=1))))
    rows = result_rows(Pick(UP, many))
    assert [text for _, text in rows] == ["second", "first"]
    assert rows[0][0].plain == "12:01  second"


def test_an_agents_info_line_names_its_model_repo_and_sprite():
    from wisp.agent_view import info
    line = info(Pick(UP, Agent("a1", "claude", "opus", running=True))).plain
    assert line == "● working  claude  model opus  tacoda/wisp  sprite wisp-fix (running)"


def test_a_row_fits_its_lines_to_the_panel():
    row = fit(agent_row(Pick(UP, agent(True)), NOW), width=14, lines=2)
    first, second = row.plain.split("\n")
    assert first == "● working  cl…" and second == "Fix the test …"
