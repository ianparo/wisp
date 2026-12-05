import pytest


@pytest.fixture(autouse=True)
def private_inbox_state(tmp_path, monkeypatch):
    """No test reads or writes the real ~/.local/state/wisp/inbox.json."""
    monkeypatch.setattr("wisp.app.DISMISSED_PATH", tmp_path / "inbox.json", raising=False)


@pytest.fixture(autouse=True)
def private_downloads(tmp_path, monkeypatch):
    """No test writes to the real ~/Downloads."""
    monkeypatch.setattr("wisp.artifacts_pane.DOWNLOADS", tmp_path / "downloads", raising=False)
