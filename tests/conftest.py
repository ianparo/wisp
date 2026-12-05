import pytest


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    """No test touches the real logs folder, the ledger, or ~/Downloads."""
    monkeypatch.setattr("wisp.artifacts_pane.DOWNLOADS", tmp_path / "downloads",
                        raising=False)
    monkeypatch.setattr("wisp.app.LOGS", tmp_path / "logs", raising=False)
    monkeypatch.setattr("wisp.commands.LOGS", tmp_path / "logs", raising=False)
