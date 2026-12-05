import pytest

from wisp.config import Settings, load


@pytest.fixture(autouse=True)
def gh_account(monkeypatch):
    """No test asks the real gh for a token."""
    asked = []
    monkeypatch.setattr("wisp.config.gh_token",
                        lambda user: asked.append(user) or ("gho_account" if user != "none" else ""))
    return asked


def test_no_file_means_defaults(tmp_path):
    assert load(tmp_path / "missing.toml") == Settings()


def test_settings_read_the_git_profile(tmp_path, monkeypatch):
    profile = tmp_path / "gitconfig"
    profile.write_text("[user]\n\tname = Ian\n\temail = tacoda@hey.com\n"
                       "[core]\n\tsshCommand = ssh -i ~/.ssh/id_tacoda\n")
    path = tmp_path / "config.toml"
    path.write_text(f'git = "{profile}"\nrepo_owners = ["tacoda"]\n')
    settings = load(path)
    assert settings.repo_owners == ("tacoda",)
    monkeypatch.setenv("SPRITES_TOKEN", "k")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "c")
    assert settings.connect().identity.email == "tacoda@hey.com"


def test_agents_get_the_claude_token_and_the_named_extras(monkeypatch):
    monkeypatch.setenv("MY_CLAUDE", "sub")
    monkeypatch.setenv("GH_TOKEN", "gh")
    monkeypatch.delenv("UNSET_ONE", raising=False)
    settings = Settings(claude_token_env="MY_CLAUDE", env=("GH_TOKEN", "UNSET_ONE"))
    assert settings.agent_env() == {"GH_TOKEN": "gh", "CLAUDE_CODE_OAUTH_TOKEN": "sub"}


def test_a_missing_claude_token_says_how_to_make_one(monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    with pytest.raises(ValueError, match="claude setup-token"):
        Settings().agent_env()


def test_a_missing_token_names_the_env_var(monkeypatch):
    monkeypatch.delenv("MY_SPRITES", raising=False)
    with pytest.raises(ValueError, match="MY_SPRITES"):
        Settings(token_env="MY_SPRITES").connect()


def test_unknown_keys_are_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[workspaces.x]\naccount = "y"\n')
    with pytest.raises(ValueError, match="unknown keys workspaces"):
        load(path)


def test_agents_get_the_gh_accounts_token_unless_env_names_one(monkeypatch, gh_account):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "c")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert Settings(gh_user="ianparo").agent_env()["GH_TOKEN"] == "gho_account"
    assert gh_account == ["ianparo"]
    assert "GH_TOKEN" not in Settings(gh_user="none").agent_env()  # gh has no token
    monkeypatch.setenv("GH_TOKEN", "mine")
    assert Settings(env=("GH_TOKEN",)).agent_env()["GH_TOKEN"] == "mine"


def test_a_repo_table_sets_its_own_setup_serve_and_evidence(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('setup = "base.sh"\nserve = "npm start"\nevidence = "npm run shots"\n'
                    '[repo."ianparo/claimdet"]\nsetup = "claimdet.sh"\nserve = "bin/dev"\n'
                    'evidence = "npx playwright test"\n')
    settings = load(path)
    assert settings.defaults_for("ianparo/claimdet") == (
        "claimdet.sh", "bin/dev", "npx playwright test")
    assert settings.defaults_for("tacoda/other") == ("base.sh", "npm start", "npm run shots")
    assert Settings().defaults_for("x/y") == ("", "", "")


def test_unknown_keys_in_a_repo_table_are_rejected(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[repo."a/b"]\nport = 3000\n')
    with pytest.raises(ValueError, match="unknown keys for a/b: port"):
        load(path)
