"""用例：tools/release/rollback.py 的计划、确认、删除顺序与已公开保护。"""

from __future__ import annotations

from release import rollback


def _tag_repo(release_repo, git_helper) -> None:
    git_helper(release_repo, "tag", "v1.2.19")
    git_helper(release_repo, "push", "origin", "v1.2.19")


def _draft_view(fake_gh) -> None:
    fake_gh.set_release_view({"isDraft": True, "url": "https://github.com/Owner/PyTeXMK/releases/tag/v1.2.19"})


def test_rollback_check_lists_plan_without_deleting(release_repo, fake_gh, git_helper, monkeypatch, capsys):
    _tag_repo(release_repo, git_helper)
    _draft_view(fake_gh)
    monkeypatch.setattr(rollback, "ROOT_DIR", release_repo)

    assert rollback.main(["--check"]) == 0

    out = capsys.readouterr().out
    assert "删除 GitHub 草稿 Release v1.2.19" in out
    assert "删除远端标签 origin/v1.2.19" in out
    assert "删除本地标签 v1.2.19" in out
    assert "--check 仅检查，未执行删除" in out
    assert "v1.2.19" in git_helper(release_repo, "tag", "-l")
    assert "refs/tags/v1.2.19" in git_helper(release_repo, "ls-remote", "--tags", "origin")
    assert not any(call["args"][:2] == ["release", "delete"] for call in fake_gh.calls())


def test_rollback_yes_deletes_draft_remote_and_local_tag(release_repo, fake_gh, git_helper, monkeypatch, capsys):
    _tag_repo(release_repo, git_helper)
    _draft_view(fake_gh)
    monkeypatch.setattr(rollback, "ROOT_DIR", release_repo)

    assert rollback.main(["--yes"]) == 0

    out = capsys.readouterr().out
    assert "已撤销 v1.2.19" in out
    assert "下一步" in out and "just upload" in out
    assert git_helper(release_repo, "tag", "-l") == ""
    assert git_helper(release_repo, "ls-remote", "--tags", "origin") == ""
    delete_calls = [call["args"] for call in fake_gh.calls() if call["args"][:2] == ["release", "delete"]]
    assert delete_calls == [["release", "delete", "v1.2.19", "--yes"]]


def test_rollback_refuses_public_release(release_repo, fake_gh, git_helper, monkeypatch, capsys):
    _tag_repo(release_repo, git_helper)
    fake_gh.set_release_view({"isDraft": False, "url": "https://github.com/Owner/PyTeXMK/releases/tag/v1.2.19"})
    monkeypatch.setattr(rollback, "ROOT_DIR", release_repo)

    assert rollback.main(["--yes"]) == 1
    err = capsys.readouterr().err
    assert "已公开发布" in err and "拒绝继续" in err
    assert "v1.2.19" in git_helper(release_repo, "tag", "-l")
    assert "refs/tags/v1.2.19" in git_helper(release_repo, "ls-remote", "--tags", "origin")
    assert not any(call["args"][:2] == ["release", "delete"] for call in fake_gh.calls())


def test_rollback_noop_when_nothing_to_clean(release_repo, fake_gh, monkeypatch, capsys):
    fake_gh.set_release_missing()
    monkeypatch.setattr(rollback, "ROOT_DIR", release_repo)

    assert rollback.main([]) == 0
    out = capsys.readouterr().out
    assert "无需清理" in out
    assert "just upload" in out


def test_rollback_declined_confirmation_keeps_tags(release_repo, fake_gh, git_helper, monkeypatch, capsys):
    _tag_repo(release_repo, git_helper)
    _draft_view(fake_gh)
    monkeypatch.setattr(rollback, "ROOT_DIR", release_repo)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "")

    assert rollback.main([]) == 0
    assert "已取消" in capsys.readouterr().out
    assert "v1.2.19" in git_helper(release_repo, "tag", "-l")
    assert not any(call["args"][:2] == ["release", "delete"] for call in fake_gh.calls())
