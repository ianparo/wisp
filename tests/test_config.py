import pytest

from wisp.config import RepoCommands, Settings, load


@pytest.fixture(autouse=True)
def gh_account(monkeypatch):
    """No test asks the real gh for a token."""
    asked = []
    monkeypatch.setattr("wisp.config.gh_token",
                        lambda user: asked.append(user) or ("gho_account" if user != "none" else ""))
    return asked


def test_no_file_means_defaults(tmp_path):
    assert load(tmp_path / "missing.toml") == Settings()


def test_a_missing_setup_script_is_an_error(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('setup = "~/nowhere/setup.sh"\n')
    with pytest.raises(ValueError, match="setup script .*nowhere/setup.sh"):
        load(path)


def test_settings_read_the_git_profile_and_repo_tables(tmp_path):
    profile = tmp_path / "gitconfig"
    profile.write_text("[user]\n\tname = Ian\n\temail = tacoda@hey.com\n")
    (tmp_path / "setup.sh").write_text("claude plugin install caveman@tacoda\n")
    path = tmp_path / "config.toml"
    path.write_text(f'org = "dev-parento"\ngit = "{profile}"\nrepo_owners = ["tacoda"]\n'
                    'setup = "setup.sh"\n'
                    '[repo."tacoda/wisp"]\nsetup = "make setup"\nserve = "make serve"\n'
                    'port = 8000\n')
    settings = load(path)
    assert settings.org == "dev-parento" and settings.repo_owners == ("tacoda",)
    assert settings.identity().email == "tacoda@hey.com"
    assert settings.setup == "claude plugin install caveman@tacoda\n"  # setup.sh, by the config
    assert settings.commands_for("tacoda/wisp") == RepoCommands("make setup", "make serve", 8000)
    assert settings.commands_for("tacoda/wisp").servable
    assert settings.commands_for("other/repo") == RepoCommands()


def test_unknown_keys_are_rejected_at_the_top_and_in_a_repo_table(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('token_env = "SPRITES_TOKEN"\n')
    with pytest.raises(ValueError, match="unknown keys token_env"):
        load(path)
    path.write_text('[repo."a/b"]\nevidence = "x"\n')
    with pytest.raises(ValueError, match="repo a/b: unknown keys evidence"):
        load(path)


def test_connect_needs_an_org_and_a_fly_login(monkeypatch):
    with pytest.raises(ValueError, match="fly orgs list"):
        Settings().connect()
    monkeypatch.setattr("wisp.config.fly_token", lambda: "")
    with pytest.raises(ValueError, match="fly auth login"):
        Settings(org="dev-parento").connect()


def test_connect_trades_the_fly_login_for_a_sprites_token(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "c")
    monkeypatch.setattr("wisp.config.fly_token", lambda: "fm2_macaroon")
    monkeypatch.setattr("wisp.config.org_slug", lambda org: "dev-parento")  # "Dev Parento" too
    traded = []
    monkeypatch.setattr("wisp.sprites.SpritesClient.create_token",
                        staticmethod(lambda mac, org: traded.append((mac, org)) or "sprites-tok"))
    sprites = Settings(org="dev-parento").connect()
    assert traded == [("fm2_macaroon", "dev-parento")]
    assert sprites.client.token == "sprites-tok" and sprites.account.org == "dev-parento"
    assert sprites.shell("wisp-a") == ["fly", "sprites", "console", "-s", "wisp-a",
                                       "-o", "dev-parento"]


def test_agents_get_the_claude_token_from_the_env_and_the_env_table(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "from-shell")
    settings = Settings(env={"GH_TOKEN": "gh", "EMPTY": ""})
    assert settings.agent_env() == {"GH_TOKEN": "gh", "CLAUDE_CODE_OAUTH_TOKEN": "from-shell"}


def test_a_config_with_secrets_must_be_private(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[env]\nSOME_TOKEN = "x"\n')
    path.chmod(0o644)
    with pytest.raises(ValueError, match="chmod 600"):
        load(path)
    path.chmod(0o600)
    assert load(path).env == {"SOME_TOKEN": "x"}


def test_an_env_list_names_shell_vars_so_the_file_may_be_readable(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_TOKEN", "from-shell")
    monkeypatch.delenv("UNSET_TOKEN", raising=False)
    path = tmp_path / "config.toml"
    path.write_text('env = ["SOME_TOKEN", "UNSET_TOKEN"]\n')
    path.chmod(0o644)
    assert load(path).env == {"SOME_TOKEN": "from-shell", "UNSET_TOKEN": ""}


def test_agents_get_the_gh_accounts_token_unless_env_names_one(monkeypatch, gh_account):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "c")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert Settings(gh_user="ianparo").agent_env()["GH_TOKEN"] == "gho_account"
    assert gh_account == ["ianparo"]
    assert "GH_TOKEN" not in Settings(gh_user="none").agent_env()  # gh has no token


def test_a_missing_claude_token_says_how_to_make_one(monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    with pytest.raises(ValueError, match="CLAUDE_CODE_OAUTH_TOKEN.*claude setup-token"):
        Settings().agent_env()
