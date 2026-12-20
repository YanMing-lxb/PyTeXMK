"""用例：tools/release/upload.py 的前置检查、打标签、等待构建与下一步指引。

每条状态分支都在临时 git 仓库（含本地 bare 远端）与假 gh 上离线验证。
"""

from __future__ import annotations

import sys

import pytest
from conftest import resp_json
from release import upload

RUNS_PATH = "repos/Owner/PyTeXMK/actions/workflows/Release.yml/runs?event=push&per_page=50"
JOBS_PATH = "repos/Owner/PyTeXMK/actions/runs/100/jobs?per_page=50"


def _prime_success_run(fake_gh, run_factory, sha: str) -> None:
    run = run_factory(100, sha=sha)
    fake_gh.respond("GET", RUNS_PATH, resp_json({"workflow_runs": [run]}))
    fake_gh.respond("GET", JOBS_PATH, resp_json({"jobs": [{"name": "build-package", "conclusion": "success"}]}))


def test_upload_success_creates_and_pushes_tag_then_waits(release_repo, fake_gh, run_factory, git_helper, capsys):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    _prime_success_run(fake_gh, run_factory, sha)

    code = upload.upload(root=release_repo, wait=True, interval=0, yes=True)

    out = capsys.readouterr().out
    assert code == 0
    assert "标签 v1.2.19 创建成功" in out
    assert "Release 构建已成功并生成草稿" in out
    assert "just promote" in out and "just rollback" in out
    assert "refs/tags/v1.2.19" in git_helper(release_repo, "ls-remote", "--tags", "origin")
    assert "v1.2.19" in git_helper(release_repo, "tag", "-l")


def test_upload_existing_local_tag_at_head_is_reused(release_repo, fake_gh, run_factory, git_helper, capsys):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    _prime_success_run(fake_gh, run_factory, sha)

    assert upload.upload(root=release_repo, wait=False, yes=True) == 0
    out = capsys.readouterr().out
    assert "跳过创建" in out
    assert "just download" in out


def test_upload_no_wait_returns_next_step_without_polling(release_repo, git_helper, capsys):
    assert upload.upload(root=release_repo, wait=False, yes=True) == 0
    out = capsys.readouterr().out
    assert "草稿 Release" in out
    assert "运行 just download" in out


def test_upload_aborts_on_dirty_worktree(release_repo, git_helper, capsys):
    (release_repo / "dirty.txt").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        upload.upload(root=release_repo, wait=False, yes=True)
    assert "工作区存在未提交改动" in capsys.readouterr().err
    assert git_helper(release_repo, "tag", "-l") == ""


def test_upload_aborts_when_not_on_main(release_repo, git_helper, capsys):
    git_helper(release_repo, "checkout", "-b", "feature")
    with pytest.raises(SystemExit):
        upload.upload(root=release_repo, wait=False, yes=True)
    assert "只能从 main 分支创建" in capsys.readouterr().err


def test_upload_aborts_when_head_ahead_of_origin(release_repo, git_helper, capsys):
    (release_repo / "ahead.txt").write_text("x", encoding="utf-8")
    git_helper(release_repo, "add", "ahead.txt")
    git_helper(release_repo, "commit", "-m", "ahead")
    with pytest.raises(SystemExit):
        upload.upload(root=release_repo, wait=False, yes=True)
    assert "本地 HEAD 与 origin/main 不一致" in capsys.readouterr().err


def test_upload_aborts_on_remote_tag_conflict(release_repo, git_helper, capsys):
    git_helper(release_repo, "tag", "v1.2.19")
    git_helper(release_repo, "push", "origin", "v1.2.19")
    (release_repo / "next.txt").write_text("x", encoding="utf-8")
    git_helper(release_repo, "add", "next.txt")
    git_helper(release_repo, "commit", "-m", "next")
    git_helper(release_repo, "push", "origin", "main")
    with pytest.raises(SystemExit):
        upload.upload(root=release_repo, wait=False, yes=True)
    assert "远端标签 v1.2.19 已存在且不指向当前 HEAD" in capsys.readouterr().err


def test_upload_aborts_when_changelog_has_unreleased_section(release_repo, git_helper, capsys):
    changelog = release_repo / "CHANGELOG.md"
    changelog.write_text("## 未发布\n\n- 草稿\n\n" + changelog.read_text(encoding="utf-8"), encoding="utf-8")
    git_helper(release_repo, "add", "CHANGELOG.md")
    git_helper(release_repo, "commit", "-m", "unreleased")
    git_helper(release_repo, "push", "origin", "main")
    with pytest.raises(SystemExit):
        upload.upload(root=release_repo, wait=False, yes=True)
    assert "未发布" in capsys.readouterr().err


def test_upload_aborts_when_changelog_lacks_version(release_repo, git_helper, capsys):
    (release_repo / "CHANGELOG.md").write_text("# CHANGELOG\n\n## v1.2.18 - 2026-11-01\n\n- 旧\n", encoding="utf-8")
    git_helper(release_repo, "add", "CHANGELOG.md")
    git_helper(release_repo, "commit", "-m", "no version")
    git_helper(release_repo, "push", "origin", "main")
    with pytest.raises(SystemExit):
        upload.upload(root=release_repo, wait=False, yes=True)
    assert "无法从 CHANGELOG.md 提取 v1.2.19" in capsys.readouterr().err


def test_upload_wait_failure_returns_error_with_rollback_hint(release_repo, fake_gh, run_factory, git_helper, capsys):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    failed = run_factory(100, sha=sha, conclusion="failure")
    fake_gh.respond("GET", RUNS_PATH, resp_json({"workflow_runs": [failed]}))
    fake_gh.respond("GET", JOBS_PATH, resp_json({"jobs": [{"name": "build-binary", "conclusion": "failure"}]}))

    code = upload.upload(root=release_repo, wait=True, interval=0, yes=True)

    err = capsys.readouterr().err
    assert code == 1
    assert "失败 job：build-binary" in err
    assert "just rollback" in err
    assert "refs/tags/v1.2.19" in git_helper(release_repo, "ls-remote", "--tags", "origin")


def test_upload_confirm_cancel_does_not_tag(release_repo, monkeypatch, git_helper, capsys):
    class _Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")

    assert upload.upload(root=release_repo, wait=False) == 0
    assert "已取消" in capsys.readouterr().out
    assert git_helper(release_repo, "tag", "-l") == ""
