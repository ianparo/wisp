from datetime import UTC, datetime, timedelta

from wisp.core import Agent, Box, Result
from wisp.inbox import Item, inbox_items, load_dismissed, save_dismissed
from wisp.view import Pick

T0 = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
UP = Box("b1", "agent-fix", "ready", live=True)


def turn_over(reply="Done.", at=T0, box=UP):
    agent = Agent("a1", "claude", None, running=False, preview="Fix it", prompts=1,
                  results=(Result(reply, at),))
    return Pick(box, agent)


def kinds(items):
    return [(item.kind, item.box_id) for item in items]


def test_a_finished_turn_lands_as_asks_or_waiting_and_a_working_agent_does_not():
    working = Pick(Box("b2", "agent-b", "running", live=True),
                   Agent("a2", "codex", None, running=True))
    assert kinds(inbox_items([turn_over("Ship it?"), working])) == [("asks", "b1")]
    assert kinds(inbox_items([turn_over("Done.")])) == [("waiting", "b1")]


def test_a_dismissed_turn_comes_back_when_the_next_turn_ends():
    first = inbox_items([turn_over("Done.", T0)])
    dismissed = {first[0].key}
    assert inbox_items([turn_over("Done.", T0)], dismissed=dismissed) == []
    later = inbox_items([turn_over("Again done.", T0 + timedelta(minutes=5))], dismissed=dismissed)
    assert kinds(later) == [("waiting", "b1")]


def test_a_sprite_issue_lands_once_per_issue():
    broken = Box("b3", "agent-c", "error", live=False, issue="setup failed: clone")
    [item] = inbox_items([Pick(broken)])
    assert (item.kind, item.text) == ("error", "setup failed: clone")


def test_the_inbox_is_oldest_first():
    newer = turn_over("Done.", T0 + timedelta(minutes=9), Box("b9", "agent-z", "ready", live=True))
    older = turn_over("Ship it?", T0)
    assert kinds(inbox_items([newer, older])) == [("asks", "b1"), ("waiting", "b9")]


def test_dismissals_survive_a_restart_and_forget_items_that_are_gone(tmp_path):
    path = tmp_path / "state" / "inbox.json"
    assert load_dismissed(path) == set()
    save_dismissed(path, {"turn:b1:a1:x", "gone"}, keep={"turn:b1:a1:x"})
    assert load_dismissed(path) == {"turn:b1:a1:x"}
    path.write_text("not json")
    assert load_dismissed(path) == set()


def test_an_item_knows_its_agent():
    [item] = inbox_items([turn_over("Ship it?")])
    assert isinstance(item, Item) and item.box_id == "b1" and item.text == "Ship it?"
