"""下载标签构建的候选工件与草稿 Release 资产，并按候选清单校验 SHA-256（可选本地核对）。

发布第 4 步：在 ``just upload`` 推送标签并生成草稿后运行。脚本会自动定位该标签的
成功 Release 构建（构建仍在进行时默认等待直到出结果），把 ``release-candidate``
工件（``release-assets.json`` + ``candidate.json``）与草稿上的发布资产下载到
``dist/candidate/``，逐文件核对字节数与 SHA-256。

前置条件：当前 HEAD 正好位于本地版本标签上、工作区干净、gh 已登录。
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from release import github_release as gh  # noqa: E402
from release.assets import verify_manifest  # noqa: E402
from shared.config import ROOT_DIR  # noqa: E402


def _target_dir(root: Path) -> Path:
    return root / "dist" / "candidate"


def _ensure_empty_target(path: Path) -> None:
    if path.exists():
        if not path.is_dir():
            raise ValueError(f"{path.name} 不是目录：{path}")
        if any(path.iterdir()):
            raise ValueError(
                f"{path.parent.name}/{path.name}/ 已有文件（上次下载的候选工件）；确认放弃可运行 just clean，"
                "或加 --force 覆盖后重试"
            )


def _check_candidate_meta(meta_path: Path, *, tag: str, commit: str, run_id: int) -> None:
    import json

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"候选元数据 candidate.json 无法读取：{exc}") from exc
    mismatches = []
    if meta.get("schema") != 1:
        mismatches.append("schema")
    if meta.get("tag") != tag:
        mismatches.append("tag")
    if meta.get("commit") != commit:
        mismatches.append("commit")
    if meta.get("run_id") != int(run_id):
        mismatches.append("run_id")
    if mismatches:
        raise ValueError(f"候选元数据 candidate.json 与当前构建不一致（{'、'.join(mismatches)}）；请重新运行 just upload")


def download(
    tag: str,
    run_id: int | None,
    slug: str,
    *,
    root: Path | None = None,
    wait: bool = True,
    interval: int = gh.DEFAULT_WAIT_INTERVAL,
    force: bool = False,
) -> dict:
    root = root or ROOT_DIR
    target = _target_dir(root)
    if not force:
        _ensure_empty_target(target)

    commit = gh.git("rev-parse", "HEAD", root=root)
    run = gh.resolve_candidate_run(slug, tag, commit, run_id=run_id, wait=wait, interval=interval, root=root)

    temp_root = Path(tempfile.mkdtemp(prefix=".release-download-", dir=root))
    temp_candidate = temp_root / "candidate"
    temp_assets = temp_root / "assets"
    temp_candidate.mkdir()
    temp_assets.mkdir()
    try:
        gh.run_gh(
            [
                "run",
                "download",
                str(run["id"]),
                "--name",
                "release-candidate",
                "--dir",
                str(temp_candidate),
                "--repo",
                slug,
            ],
            root=root,
        )
        gh.run_gh(["release", "download", tag, "--dir", str(temp_assets), "--repo", slug], root=root)
        manifest_path = temp_candidate / "release-assets.json"
        if not manifest_path.is_file():
            raise ValueError("release-candidate 工件缺少 release-assets.json")
        try:
            verify_manifest(temp_assets, manifest_path)
        except SystemExit as exc:
            raise ValueError(str(exc)) from exc
        _check_candidate_meta(temp_candidate / "candidate.json", tag=tag, commit=commit, run_id=int(run["id"]))

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for item in temp_assets.iterdir():
            shutil.move(str(item), str(target / item.name))
        for name in ("release-assets.json", "candidate.json"):
            shutil.move(str(temp_candidate / name), str(target / name))
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
    return run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", type=int, default=None, help="指定 tag 构建运行 ID；默认自动查找成功运行")
    parser.add_argument("--no-wait", action="store_true", help="标签构建仍在进行时立即报错退出，不自动等待")
    parser.add_argument("--interval", type=int, default=gh.DEFAULT_WAIT_INTERVAL, help="自动等待时的轮询间隔秒数")
    parser.add_argument("--force", action="store_true", help="覆盖 dist/candidate/ 已存在的上次下载内容")
    args = parser.parse_args(argv)

    try:
        gh.ensure_clean_worktree(root=ROOT_DIR)
        tag = gh.current_tag(root=ROOT_DIR)
        slug = gh.repo_slug(root=ROOT_DIR)
        run = download(tag, args.run_id, slug, root=ROOT_DIR, wait=not args.no_wait, interval=args.interval, force=args.force)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        print(
            "下一步：按上方提示处理后重新运行 just download（默认会自动等待进行中的标签构建直到出结果）。",
            file=sys.stderr,
        )
        print(
            "        若决定放弃本次发布，运行 just rollback 可撤销本地/远端标签并删除未公开的草稿 Release。",
            file=sys.stderr,
        )
        return 1

    print(f"✓ 已下载 {tag} 候选工件与草稿资产（运行 #{run['id']}：{run.get('html_url', '')}）")
    print("  dist/candidate/：wheel、sdist、三平台 zip、release-assets.json、candidate.json（哈希已按候选清单校验）")
    print("下一步：确认资产无误后运行 just promote 公开草稿 Release 并发布 WinGet / PyPI；")
    print("        若决定放弃本次发布，运行 just rollback 可撤销本地/远端标签并删除草稿 Release。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
