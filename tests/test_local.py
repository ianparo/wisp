from types import SimpleNamespace

from wisp import local


def test_git_profile_gives_identity(tmp_path):
    profile = tmp_path / "gitconfig"
    profile.write_text("[user]\n\tname = Ian Johnson\n\temail = tacoda@hey.com\n"
                       "[core]\n\tsshCommand = ssh -i ~/.ssh/id_tacoda\n")
    identity = local.git_identity(str(profile))
    assert (identity.name, identity.email) == ("Ian Johnson", "tacoda@hey.com")
    assert identity.command() == ("git config --global user.name 'Ian Johnson' && "
                                  "git config --global user.email tacoda@hey.com")


def test_list_repos_asks_gh_per_owner_as_the_chosen_user(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs.get("env", {}).get("GH_TOKEN")))
        out = "tok\n" if command[1] == "auth" else f"{command[3]}/b\n{command[3]}/a\n"
        return SimpleNamespace(stdout=out, returncode=0)
    monkeypatch.setattr(local.subprocess, "run", fake_run)

    assert local.list_repos(("tacoda", "parento"), "tacoda") == [
        "parento/a", "parento/b", "tacoda/a", "tacoda/b"]
    assert calls[0][0][:4] == ["gh", "auth", "token", "--user"]
    assert {token for _, token in calls[1:]} == {"tok"}


def test_an_org_name_or_slug_becomes_its_slug(monkeypatch):
    out = '{"dev-parento": "Dev Parento", "personal": "Ian Johnson"}'
    monkeypatch.setattr(local.subprocess, "run",
                        lambda command, **kwargs: SimpleNamespace(stdout=out, returncode=0))
    assert local.org_slug("Dev Parento") == "dev-parento"
    assert local.org_slug("dev-parento") == "dev-parento"
    assert local.org_slug("unknown") == "unknown"
