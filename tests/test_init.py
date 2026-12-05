import pytest

from wisp.config import load
from wisp.init import init


def answers(*replies):
    queue = list(replies)
    return lambda prompt: queue.pop(0)


@pytest.fixture(autouse=True)
def one_org(monkeypatch):
    monkeypatch.setattr("wisp.init.fly_orgs", lambda: {"dev-parento": "Dev Parento"})


def test_init_writes_a_private_config_that_loads(tmp_path):
    path = tmp_path / "wisp" / "config.toml"
    init(path, ask=answers("", "~/.gitconfig-tacoda", "tacoda, ianparo"),
         ask_secret=answers('tok"en'))
    assert path.stat().st_mode & 0o777 == 0o600
    settings = load(path)
    assert settings.org == "dev-parento"  # the only org is the default
    assert settings.claude_token == 'tok"en' and settings.git == "~/.gitconfig-tacoda"
    assert settings.repo_owners == ("tacoda", "ianparo")


def test_blank_answers_leave_keys_out(tmp_path):
    path = tmp_path / "config.toml"
    init(path, ask=answers("my-org", "", ""), ask_secret=answers(""))
    assert load(path).claude_token == "" and "repo_owners" not in path.read_text()


def test_init_needs_an_org(tmp_path, monkeypatch):
    monkeypatch.setattr("wisp.init.fly_orgs", lambda: {})
    with pytest.raises(ValueError, match="fly orgs list"):
        init(tmp_path / "config.toml", ask=answers(""), ask_secret=answers(""))


def test_init_keeps_an_existing_file_unless_forced(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('org = "old"\n')
    path.chmod(0o644)
    with pytest.raises(ValueError, match="--force"):
        init(path, ask=answers(), ask_secret=answers())
    init(path, ask=answers("new", "", ""), ask_secret=answers("t"), force=True)
    assert load(path).org == "new" and path.stat().st_mode & 0o777 == 0o600
