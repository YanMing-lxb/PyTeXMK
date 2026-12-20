"""用例：tools/release/promote.py 的候选复核、草稿查找、dispatch 与运行跟踪。"""

from __future__ import annotations

import sys

from conftest import resp_json, resp_text
from release import promote

TAG_RUNS_PATH = "repos/Owner/PyTeXMK/actions/workflows/Release.yml/runs?event=push&per_page=50"
DISPATCH_RUNS_PATH = "repos/Owner/PyTeXMK/actions/workflows/Release.yml/runs?event=workflow_dispatch&per_page=50"
RELEASE_TAG_PATH = "repos/Owner/PyTeXMK/releases/tags/v1.2.19"
RELEASE_LIST_PATH = "repos/Owner/PyTeXMK/releases?per_page=100"
DISPATCH_PATH = "repos/Owner/PyTeXMK/actions/workflows/Release.yml/dispatches"
RUN_PATH = "repos/Owner/PyTeXMK/actions/runs/555"
JOBS_PATH = "repos/Owner/PyTeXMK/actions/runs/555/jobs?per_page=50"


def _prime_promote(
    fake_gh,
    run_factory,
    sha: str,
    *,
    draft: bool = True,
    dispatch_conclusion: str = "success",
) -> None:
    candidate = run_factory(100, sha=sha)
    fake_gh.respond("GET", TAG_RUNS_PATH, resp_json({"workflow_runs": [candidate]}))
    fake_gh.respond("GET", RELEASE_TAG_PATH, resp_json({"tag_name": "v1.2.19", "draft": draft, "url": "u"}))
    promoted = run_factory(555, event="workflow_dispatch", sha=sha, tag="main", branch="main")
    # 第 1 次是 dispatch 前的 known_ids 快照，第 2 次起是等待新运行出现
    fake_gh.respond("GET", DISPATCH_RUNS_PATH, resp_json({"workflow_runs": []}), resp_json({"workflow_runs": [promoted]}))
    fake_gh.respond("POST", DISPATCH_PATH, resp_json({}))
    fake_gh.respond("GET", RUN_PATH, resp_json({"status": "completed", "conclusion": dispatch_conclusion}))
    fake_gh.respond(
        "GET",
        JOBS_PATH,
        resp_json(
            {
                "jobs": [
                    {"name": "Promote draft release", "conclusion": "success"},
                    {"name": "Publish to WinGet", "conclusion": dispatch_conclusion},
                ]
            }
        ),
    )


def test_promote_success_dispatches_and_reports_jobs(
    release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    _prime_promote(fake_gh, run_factory, sha)
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    code = promote.main(["--yes", "--interval", "0"])

    out = capsys.readouterr().out
    assert code == 0
    payloads = fake_gh.api_payloads("POST", DISPATCH_PATH)
    assert payloads == [
        {
            "ref": "v1.2.19",
            "inputs": {"dry_run": "false", "winget_auto_submit": "true", "candidate_run_id": "100"},
        }
    ]
    assert "晋升运行地址" in out
    assert "[OK] Promote draft release -> success" in out
    assert "下一步" in out and "WinGet PR" in out


def test_promote_already_public_prints_notice_and_continues(
    release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    _prime_promote(fake_gh, run_factory, sha, draft=False)
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    assert promote.main(["--yes", "--no-watch"]) == 0
    out = capsys.readouterr().out
    assert "已公开" in out and "补齐" in out
    assert fake_gh.api_payloads("POST", DISPATCH_PATH)


def test_promote_no_watch_and_no_winget_submit(
    release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    _prime_promote(fake_gh, run_factory, sha)
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    assert promote.main(["--yes", "--no-watch", "--no-winget-submit"]) == 0
    payloads = fake_gh.api_payloads("POST", DISPATCH_PATH)
    assert payloads[0]["inputs"]["winget_auto_submit"] == "false"
    assert "等待远端运行结束后" in capsys.readouterr().out


def test_promote_missing_draft_release_stops(release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    candidate = run_factory(100, sha=sha)
    fake_gh.respond("GET", TAG_RUNS_PATH, resp_json({"workflow_runs": [candidate]}))
    fake_gh.respond("GET", RELEASE_TAG_PATH, resp_text("", exit_code=1, stderr="gh: Not Found (HTTP 404)"))
    fake_gh.respond("GET", RELEASE_LIST_PATH, resp_json([]))
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    code = promote.main(["--yes"])

    err = capsys.readouterr().err
    assert code == 1
    assert "未找到标签 v1.2.19 的草稿 Release" in err
    assert fake_gh.api_payloads("POST", DISPATCH_PATH) == []


def test_promote_requires_local_tag_at_head(release_repo, monkeypatch, capsys):
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)
    monkeypatch.setattr(sys, "argv", ["promote.py", "--yes"])

    assert promote.main(["--yes"]) == 1
    out = capsys.readouterr()
    assert "本地缺少标签 v1.2.19" in out.err
    assert "just download" in out.err


def test_promote_candidate_run_failed_stops(release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    failed = run_factory(100, sha=sha, conclusion="failure")
    fake_gh.respond("GET", TAG_RUNS_PATH, resp_json({"workflow_runs": [failed]}))
    fake_gh.respond("GET", "repos/Owner/PyTeXMK/actions/runs/100/jobs?per_page=50", resp_json({"jobs": []}))
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    assert promote.main(["--yes"]) == 1
    assert "Release 构建未成功" in capsys.readouterr().err


def test_promote_dispatch_permission_failure(release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    _prime_promote(fake_gh, run_factory, sha)
    fake_gh.respond("POST", DISPATCH_PATH, resp_text("", exit_code=1, stderr="gh: Resource not accessible (HTTP 403)"))
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    assert promote.main(["--yes", "--no-watch"]) == 1
    err = capsys.readouterr().err
    assert "触发 Release.yml 晋升运行失败" in err
    assert "actions:write" in err


def test_promote_run_failure_returns_error_with_rollback_hint(
    release_repo, fake_gh, run_factory, git_helper, monkeypatch, capsys
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    _prime_promote(fake_gh, run_factory, sha, dispatch_conclusion="failure")
    monkeypatch.setattr(promote, "ROOT_DIR", release_repo)

    assert promote.main(["--yes", "--interval", "0"]) == 1
    captured = capsys.readouterr()
    assert "[!!] Publish to WinGet -> failure" in captured.out
    assert "晋升运行未成功" in captured.err
    assert "just rollback" in captured.err
