"""创建并推送版本标签（发布第 3 步：本地打 tag 入口）。

标签守卫与预检（与 egasp 一致）：
    · 工作区干净、当前分支为 main、HEAD 与 origin/main 一致；
    · 远端不存在指向其他提交的同名标签；
    · CHANGELOG.md 没有遗留「未发布」章节，且已有当前版本章节作为 Release 正文。

推送标签后 Release.yml 会构建三平台产物并创建**草稿** Release（不公开、不推
PyPI / WinGet）；本脚本默认等待标签构建结束并报告各 job 结果（``--no-wait``
可跳过等待）。

用法：
    uv run --no-project python tools/release/upload.py
    uv run --no-project python tools/release/upload.py --no-wait --interval 15
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from release import github_release as gh  # noqa: E402
from release.changelog_notes import extract  # noqa: E402
from shared.config import ROOT_DIR  # noqa: E402

CONFIRM_PROMPT = "是否继续？输入 y 回车确认，输入 n 或直接回车取消 (y/N)"


def _abort(message: str) -> NoReturn:
    print(f"✗ {message}", file=sys.stderr)
    print(
        "下一步：按上方提示修正后重新运行 just upload；若远端已存在指向旧提交的标签，先确认是否需要调整版本号或手动处理旧标签。",
        file=sys.stderr,
    )
    sys.exit(1)


def _git(args: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _extract_release_notes(tag_name: str, root: Path) -> str:
    changelog = root / "CHANGELOG.md"
    if not changelog.is_file():
        _abort(f"缺少 {changelog}")
    text = changelog.read_text(encoding="utf-8")
    if "## 未发布" in text:
        _abort("CHANGELOG.md 仍存在「未发布」章节，请先合并到当前版本并提升版本号")
    try:
        body = extract(tag_name, changelog)
    except ValueError as exc:
        _abort(f"无法从 CHANGELOG.md 提取 {tag_name} 发布说明: {exc}")
    if not body.strip():
        _abort(f"{tag_name} 发布说明为空")
    return body


def preflight(tag_name: str, root: Path) -> str:
    """执行上传前全部检查，返回当前 HEAD 的 SHA。"""
    status = _git(["status", "--porcelain"], root)
    if status.returncode != 0:
        _abort(f"检查工作区失败: {status.stderr.strip()}")
    if status.stdout.strip():
        _abort("工作区存在未提交改动，请先提交并推送后再打标签")

    branch = _git(["branch", "--show-current"], root)
    if branch.returncode != 0 or branch.stdout.strip() != "main":
        _abort(f"发布标签只能从 main 分支创建，当前为 {branch.stdout.strip() or '未知'}")

    head = _git(["rev-parse", "HEAD"], root)
    if head.returncode != 0:
        _abort(f"读取 HEAD 失败: {head.stderr.strip()}")
    head_sha = head.stdout.strip()

    remote = _git(["ls-remote", "origin", "refs/heads/main", f"refs/tags/{tag_name}", f"refs/tags/{tag_name}^{{}}"], root)
    if remote.returncode != 0:
        _abort(f"读取远端分支/标签失败: {remote.stderr.strip()}")
    remote_main = None
    remote_tag_shas: set[str] = set()
    for line in remote.stdout.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        sha, ref = parts
        if ref == "refs/heads/main":
            remote_main = sha
        elif ref in (f"refs/tags/{tag_name}", f"refs/tags/{tag_name}^{{}}"):
            remote_tag_shas.add(sha)
    if remote_main != head_sha:
        _abort("本地 HEAD 与 origin/main 不一致，请先推送或同步 main 分支")
    if remote_tag_shas and head_sha not in remote_tag_shas:
        _abort(f"远端标签 {tag_name} 已存在且不指向当前 HEAD，拒绝覆盖")

    _extract_release_notes(tag_name, root)
    return head_sha


def _confirm() -> bool:
    try:
        answer = input(f"{CONFIRM_PROMPT}: ").strip().lower()
    except EOFError, KeyboardInterrupt:
        return False
    return answer in {"y", "yes"}


def upload(
    *,
    root: Path | None = None,
    wait: bool = True,
    interval: int = gh.DEFAULT_WAIT_INTERVAL,
    yes: bool = False,
    slug: str | None = None,
) -> int:
    root = root or ROOT_DIR
    tag_name = f"v{gh.read_version(root)}"
    head_sha = preflight(tag_name, root)

    if not yes and sys.stdin.isatty() and not _confirm():
        print("已取消：未创建标签、未推送。")
        return 0

    existing = _git(["tag", "-l", tag_name], root)
    if existing.returncode != 0:
        print(f"✗ 检查标签 {tag_name} 失败: {existing.stderr.strip()}", file=sys.stderr)
        return 1

    if existing.stdout.strip():
        tag_sha = _git(["rev-list", "-n", "1", tag_name], root)
        if tag_sha.returncode != 0 or tag_sha.stdout.strip() != head_sha:
            _abort(f"标签 {tag_name} 已存在且不指向当前 HEAD，拒绝覆盖；请先确认版本号或手动处理旧标签")
        print(f"ℹ️ 标签 {tag_name} 已存在并指向当前 HEAD，跳过创建")
    else:
        created = _git(["tag", tag_name], root)
        if created.returncode != 0:
            _abort(f"标签 {tag_name} 创建失败: {created.stderr.strip() or created.stdout.strip()}")
        print(f"✓ 标签 {tag_name} 创建成功")

    pushed = _git(["push", "origin", tag_name], root)
    if pushed.returncode != 0:
        detail = pushed.stderr.strip() or pushed.stdout.strip()
        print(f"✗ 标签 {tag_name} 推送失败: {detail}", file=sys.stderr)
        print(
            "下一步：检查网络与远端权限后重新运行 just upload（标签已在本地时不会重复创建）。",
            file=sys.stderr,
        )
        return 1
    print(f"✓ 标签 {tag_name} 推送成功")
    print(f"ℹ️ 已推送标签 {tag_name}。Release 工作流将构建产物并生成 GitHub 草稿 Release，公开仍需 just promote。")

    if not wait:
        print("下一步：运行 just download 下载候选工件并核对哈希（会自动等待标签构建完成），或直接运行 just promote。")
        return 0

    try:
        slug = slug or gh.repo_slug(root=root)
        run = gh.resolve_candidate_run(slug, tag_name, head_sha, wait=True, interval=interval, root=root, log=print)
        print(f"✓ 标签 {tag_name} 的 Release 构建已成功并生成草稿（运行 #{run['id']}：{run.get('html_url', '')}）")
    except (ValueError, OSError) as exc:
        print(f"✗ 标签 {tag_name} 已推送，但等待构建结果失败：{exc}", file=sys.stderr)
        print(
            "下一步：按上方链接查看 Actions 日志；修复后运行 just rollback 撤销本次标签与草稿，"
            "重新提交后再运行 just upload；若只是 gh 未登录导致无法跟踪，可先执行 gh auth login 再运行 just download。",
            file=sys.stderr,
        )
        return 1

    print("下一步：运行 just download 下载候选工件并核对哈希，确认后运行 just promote 公开草稿并发布 WinGet / PyPI；")
    print("        若决定放弃本次发布，运行 just rollback 撤销标签与草稿。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-wait", action="store_true", help="推送标签后立即返回，不等待标签构建结果")
    parser.add_argument("--interval", type=int, default=gh.DEFAULT_WAIT_INTERVAL, help="等待构建时的轮询间隔秒数")
    parser.add_argument("--yes", action="store_true", help="跳过交互确认，直接打标签并推送")
    args = parser.parse_args(argv)
    return upload(wait=not args.no_wait, interval=args.interval, yes=args.yes)


if __name__ == "__main__":
    raise SystemExit(main())
