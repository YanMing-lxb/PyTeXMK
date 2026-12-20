"""用例：tools/release/github_release.py、changelog_notes.py、assets.py 的离线行为。

背景：发布脚本共用 git/gh 封装与候选运行定位；这里用临时 git 仓库 + 假 gh 脚本
验证标签守卫、候选运行轮询/失败报告、Release 查找与候选清单校验，不访问网络。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import resp_json, resp_text
from release import github_release as gh
from release.assets import verify_manifest
from release.changelog_notes import extract

RUNS_PATH = "repos/Owner/PyTeXMK/actions/workflows/Release.yml/runs?event=push&per_page=50"
JOBS_PATH = "repos/Owner/PyTeXMK/actions/runs/100/jobs?per_page=50"


def test_changelog_notes_extracts_version_section(tmp_path: Path):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# CHANGELOG\n\n## 未发布\n\n- 草稿\n\n## v1.2.19 - 2026-12-14\n\n### 修复\n\n- 条目\n\n## v1.2.18\n\n- 旧\n",
        encoding="utf-8",
    )
    assert extract("v1.2.19", changelog) == "## v1.2.19 - 2026-12-14\n\n### 修复\n\n- 条目\n"
    assert extract("1.2.19", changelog).startswith("## v1.2.19")
    with pytest.raises(ValueError, match="找不到版本"):
        extract("v9.9.9", changelog)


def test_read_version_and_current_tag_guard(release_repo: Path, git_helper):
    assert gh.read_version(release_repo) == "1.2.19"
    with pytest.raises(ValueError, match="本地缺少标签 v1.2.19"):
        gh.current_tag(release_repo)
    git_helper(release_repo, "tag", "v1.2.19")
    assert gh.current_tag(release_repo) == "v1.2.19"
    (release_repo / "new.txt").write_text("x", encoding="utf-8")
    git_helper(release_repo, "add", "new.txt")
    git_helper(release_repo, "commit", "-m", "ahead")
    with pytest.raises(ValueError, match="不一致"):
        gh.current_tag(release_repo)


def test_ensure_clean_worktree_rejects_dirty(release_repo: Path):
    gh.ensure_clean_worktree(release_repo)
    (release_repo / "untracked.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="未提交或未跟踪"):
        gh.ensure_clean_worktree(release_repo)


def test_resolve_candidate_run_waits_until_success(fake_gh, run_factory, release_repo: Path, git_helper):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    running = run_factory(100, sha=sha, status="in_progress", conclusion=None)
    success = run_factory(100, sha=sha)
    fake_gh.respond("GET", RUNS_PATH, resp_json({"workflow_runs": [running]}), resp_json({"workflow_runs": [success]}))
    logs: list[str] = []
    run = gh.resolve_candidate_run(
        "Owner/PyTeXMK", "v1.2.19", sha, wait=True, interval=0, attempts=5, root=release_repo, log=logs.append
    )
    assert run["id"] == 100
    assert any("仍在进行中" in line for line in logs)


def test_resolve_candidate_run_reports_failed_jobs(fake_gh, run_factory, release_repo: Path, git_helper):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    failed = run_factory(100, sha=sha, conclusion="failure")
    fake_gh.respond("GET", RUNS_PATH, resp_json({"workflow_runs": [failed]}))
    fake_gh.respond("GET", JOBS_PATH, resp_json({"jobs": [{"name": "build-binary", "conclusion": "failure"}]}))
    with pytest.raises(ValueError) as excinfo:
        gh.resolve_candidate_run("Owner/PyTeXMK", "v1.2.19", sha, wait=False, root=release_repo)
    message = str(excinfo.value)
    assert "失败 job：build-binary" in message
    assert "just rollback" in message


def test_find_candidate_run_rejects_no_match(fake_gh, release_repo: Path, git_helper):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    fake_gh.respond("GET", RUNS_PATH, resp_json({"workflow_runs": []}))
    with pytest.raises(ValueError, match="未找到标签 v1.2.19 对应的成功 Release 构建运行"):
        gh.find_candidate_run("Owner/PyTeXMK", "v1.2.19", sha, root=release_repo)


def test_validate_candidate_run_checks_identity(run_factory, release_repo: Path, git_helper):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    good = run_factory(100, sha=sha)
    gh.validate_candidate_run(good, "Owner/PyTeXMK", "v1.2.19", sha)
    bad = run_factory(101, sha=sha, event="workflow_dispatch", branch="main", path=".github/workflows/CI.yml")
    with pytest.raises(ValueError) as excinfo:
        gh.validate_candidate_run(bad, "Owner/PyTeXMK", "v1.2.19", sha)
    message = str(excinfo.value)
    assert "工作流路径" in message and "触发事件为 tag push" in message and "标签一致" in message


def test_find_release_falls_back_to_list_for_draft(fake_gh, release_repo: Path):
    fake_gh.respond(
        "GET",
        "repos/Owner/PyTeXMK/releases/tags/v1.2.19",
        resp_text("", exit_code=1, stderr="gh: Not Found (HTTP 404)"),
    )
    fake_gh.respond(
        "GET",
        "repos/Owner/PyTeXMK/releases?per_page=100",
        resp_json([{"tag_name": "v1.2.19", "draft": True, "url": "https://example.invalid/draft"}]),
    )
    release = gh.find_release("Owner/PyTeXMK", "v1.2.19", root=release_repo)
    assert release["draft"] is True


def test_find_release_raises_when_missing(fake_gh, release_repo: Path):
    fake_gh.respond(
        "GET",
        "repos/Owner/PyTeXMK/releases/tags/v1.2.19",
        resp_text("", exit_code=1, stderr="gh: Not Found (HTTP 404)"),
    )
    fake_gh.respond("GET", "repos/Owner/PyTeXMK/releases?per_page=100", resp_json([]))
    with pytest.raises(ValueError, match="未找到标签 v1.2.19 的 Release"):
        gh.find_release("Owner/PyTeXMK", "v1.2.19", root=release_repo)


def test_verify_manifest_full_and_python_only(asset_bundle, tmp_path: Path, monkeypatch):
    bundle = asset_bundle("abc123", "v1.2.19")
    dist = tmp_path / "dist"
    dist.mkdir()
    for name, content in bundle["files"].items():
        (dist / name).write_bytes(content.encode("utf-8"))
    manifest_path = tmp_path / "release-assets.json"
    manifest_path.write_bytes(bundle["manifest_text"].encode("utf-8"))
    verify_manifest(dist, manifest_path)

    # 显式期望的 tag / commit 与清单一致时通过；不一致时拒绝
    verify_manifest(dist, manifest_path, expect_tag="v1.2.19", expect_commit="abc123")
    with pytest.raises(SystemExit, match="tag v1.2.19 differs from v9.9.9"):
        verify_manifest(dist, manifest_path, expect_tag="v9.9.9")
    with pytest.raises(SystemExit, match="commit abc123 differs from deadbeef"):
        verify_manifest(dist, manifest_path, expect_commit="deadbeef")

    # 环境变量里的 CI 上下文不得暗中影响校验（单测运行在 CI 上时 GITHUB_REF_NAME 是分支名）
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    monkeypatch.setenv("GITHUB_SHA", "0" * 40)
    verify_manifest(dist, manifest_path)

    # --python-only：允许目录里存在 zip 等非 Python 资产，仍校验 wheel / sdist
    (dist / "unexpected.txt").write_bytes(b"x")
    with pytest.raises(SystemExit, match="differs from candidate manifest"):
        verify_manifest(dist, manifest_path)
    verify_manifest(dist, manifest_path, python_only=True)

    # --python-only 仍会拦截被篡改的 wheel
    whl = next(dist.glob("*.whl"))
    whl.write_bytes(b"tampered")
    with pytest.raises(SystemExit, match="differs from candidate manifest"):
        verify_manifest(dist, manifest_path, python_only=True)


def test_report_jobs_marks_failures():
    logs: list[str] = []
    ok = gh.report_jobs(
        [
            {"name": "build", "conclusion": "success"},
            {"name": "publish", "conclusion": "skipped"},
            {"name": "winget", "conclusion": "failure"},
        ],
        log=logs.append,
    )
    assert ok is False
    assert any("[OK] build" in line for line in logs)
    assert any("[!!] winget" in line for line in logs)
