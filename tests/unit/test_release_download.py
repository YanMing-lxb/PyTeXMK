"""用例：tools/release/download.py 的候选下载、清单校验与失败清理。"""

from __future__ import annotations

import sys

import pytest
from conftest import resp_json
from release import download

RUNS_PATH = "repos/Owner/PyTeXMK/actions/workflows/Release.yml/runs?event=push&per_page=50"


def _prime(fake_gh, run_factory, sha: str, bundle: dict, *, run_id: int = 100) -> None:
    run = run_factory(run_id, sha=sha)
    fake_gh.respond("GET", RUNS_PATH, resp_json({"workflow_runs": [run]}))
    fake_gh.set_run_download(
        "release-candidate",
        {"release-assets.json": bundle["manifest_text"], "candidate.json": bundle["candidate_text"]},
    )
    release_files = dict(bundle["files"])
    release_files["release-assets.json"] = bundle["manifest_text"]
    fake_gh.set_release_download(release_files)


def test_download_success_verifies_and_writes_dist_candidate(
    release_repo, fake_gh, run_factory, git_helper, asset_bundle, monkeypatch, capsys
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    bundle = asset_bundle(sha)
    _prime(fake_gh, run_factory, sha, bundle)
    # 模拟 GitHub Actions runner 注入的分支上下文：下载校验不得被这些环境变量污染
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    monkeypatch.setenv("GITHUB_SHA", "f" * 40)
    monkeypatch.setattr(download, "ROOT_DIR", release_repo)

    code = download.main([])

    out = capsys.readouterr().out
    assert code == 0
    target = release_repo / "dist" / "candidate"
    assert {path.name for path in target.iterdir()} == set(bundle["files"]) | {"release-assets.json", "candidate.json"}
    assert (target / "candidate.json").read_text(encoding="utf-8") == bundle["candidate_text"]
    assert "哈希已按候选清单校验" in out
    assert "just promote" in out and "just rollback" in out


def test_download_refuses_non_empty_target(release_repo, git_helper):
    git_helper(release_repo, "tag", "v1.2.19")
    target = release_repo / "dist" / "candidate"
    target.mkdir(parents=True)
    (target / "old.txt").write_text("old", encoding="utf-8")
    with pytest.raises(ValueError, match="已有文件"):
        download.download("v1.2.19", None, "Owner/PyTeXMK", root=release_repo, wait=False, interval=0)


def test_download_force_overwrites_previous_target(
    release_repo, fake_gh, run_factory, git_helper, asset_bundle
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    bundle = asset_bundle(sha)
    _prime(fake_gh, run_factory, sha, bundle)
    target = release_repo / "dist" / "candidate"
    target.mkdir(parents=True)
    (target / "old.txt").write_text("old", encoding="utf-8")

    download.download("v1.2.19", None, "Owner/PyTeXMK", root=release_repo, wait=False, interval=0, force=True)

    assert not (target / "old.txt").exists()
    assert (target / "candidate.json").is_file()


def test_download_rejects_tampered_asset(
    release_repo, fake_gh, run_factory, git_helper, asset_bundle, monkeypatch, capsys
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    bundle = asset_bundle(sha)
    _prime(fake_gh, run_factory, sha, bundle)
    tampered = dict(bundle["files"])
    whl = next(name for name in tampered if name.endswith(".whl"))
    tampered[whl] = "tampered\n"
    fake_gh.set_release_download({**tampered, "release-assets.json": bundle["manifest_text"]})
    monkeypatch.setattr(download, "ROOT_DIR", release_repo)

    code = download.main(["--no-wait"])

    err = capsys.readouterr().err
    assert code == 1
    assert "differs from candidate manifest" in err
    assert "just rollback" in err
    assert not (release_repo / "dist" / "candidate").exists()


def test_download_rejects_mismatched_candidate_metadata(
    release_repo, fake_gh, run_factory, git_helper, asset_bundle
):
    sha = git_helper(release_repo, "rev-parse", "HEAD")
    git_helper(release_repo, "tag", "v1.2.19")
    bundle = asset_bundle(sha, run_id=999)
    _prime(fake_gh, run_factory, sha, bundle)
    with pytest.raises(ValueError, match="run_id"):
        download.download("v1.2.19", None, "Owner/PyTeXMK", root=release_repo, wait=False, interval=0)


def test_download_main_requires_local_tag(release_repo, git_helper, monkeypatch, capsys):
    monkeypatch.setattr(download, "ROOT_DIR", release_repo)
    monkeypatch.setattr(sys, "argv", ["download.py"])
    assert download.main([]) == 1
    err = capsys.readouterr().err
    assert "本地缺少标签 v1.2.19" in err
    assert "just rollback" in err
