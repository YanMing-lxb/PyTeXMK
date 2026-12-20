"""撤销当前版本尚未公开的发布内容：删除本地标签、远端标签与 GitHub 草稿 Release。

仅处理未公开的草稿 Release：若 Release 已公开发布，拒绝任何删除，避免影响已发布版本。
不会改动 main 分支提交、Actions 运行记录以及本地 dist/。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from release import github_release as gh  # noqa: E402
from shared.config import ROOT_DIR  # noqa: E402

CONFIRM_PROMPT = "是否继续？输入 y 回车确认，输入 n 或直接回车取消 (y/N)"


def _run(command: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _detail(result: subprocess.CompletedProcess[str]) -> str:
    return result.stderr.strip() or result.stdout.strip() or f"exit={result.returncode}"


def _local_tag_sha(tag: str, root: Path) -> str | None:
    result = _run(["git", "rev-list", "-n", "1", tag], root)
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout.strip()


def _remote_tag_sha(tag: str, root: Path) -> str | None:
    result = _run(["git", "ls-remote", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"], root)
    if result.returncode != 0:
        raise ValueError(f"读取远端标签失败：{_detail(result)}")
    shas = [line.split()[0] for line in result.stdout.splitlines() if len(line.split()) == 2]
    return shas[-1] if shas else None


def _release_state(tag: str, root: Path) -> dict | None:
    result = _run([*gh.GH_COMMAND, "release", "view", tag, "--json", "isDraft,url"], root)
    if result.returncode != 0:
        detail = _detail(result)
        lowered = detail.lower()
        if "not found" in lowered or "could not resolve" in lowered:
            return None
        raise ValueError(f"查询 GitHub Release 失败：{detail}（请确认 gh 已安装并登录）")
    return json.loads(result.stdout) if result.stdout.strip() else None


def plan_rollback(tag: str, root: Path) -> dict:
    """收集待清理的本地标签、远端标签与草稿 Release；已公开的 Release 直接拒绝。"""
    local_sha = _local_tag_sha(tag, root)
    remote_sha = _remote_tag_sha(tag, root)
    release = _release_state(tag, root)
    if release and release.get("isDraft") is not True:
        raise ValueError(f"Release {tag} 已公开发布（{release.get('url', '')}），rollback 只撤销未公开的草稿，拒绝继续")
    return {"tag": tag, "local_sha": local_sha, "remote_sha": remote_sha, "release": release}


def describe_plan(plan: dict) -> list[str]:
    tag = plan["tag"]
    lines: list[str] = []
    if plan["release"]:
        lines.append(f"删除 GitHub 草稿 Release {tag}（{plan['release'].get('url', '')}）")
    if plan["remote_sha"]:
        lines.append(f"删除远端标签 origin/{tag}（{plan['remote_sha'][:12]}）")
    if plan["local_sha"]:
        lines.append(f"删除本地标签 {tag}（{plan['local_sha'][:12]}）")
    return lines


def execute_rollback(plan: dict, root: Path) -> list[str]:
    """按草稿 Release → 远端标签 → 本地标签的顺序删除，返回已删除项。"""
    tag = plan["tag"]
    done: list[str] = []
    if plan["release"]:
        result = _run([*gh.GH_COMMAND, "release", "delete", tag, "--yes"], root)
        if result.returncode != 0:
            raise ValueError(f"删除草稿 Release 失败：{_detail(result)}")
        done.append(f"草稿 Release {tag}")
    if plan["remote_sha"]:
        result = _run(["git", "push", "origin", f":refs/tags/{tag}"], root)
        if result.returncode != 0:
            raise ValueError(f"删除远端标签 {tag} 失败：{_detail(result)}")
        done.append(f"远端标签 {tag}")
    if plan["local_sha"]:
        result = _run(["git", "tag", "-d", tag], root)
        if result.returncode != 0:
            raise ValueError(f"删除本地标签 {tag} 失败：{_detail(result)}")
        done.append(f"本地标签 {tag}")
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="", help="要撤销的版本标签（默认当前版本 v<__version__>）")
    parser.add_argument("--check", action="store_true", help="只检查并列出将清理的内容，不执行删除")
    parser.add_argument("--yes", action="store_true", help="跳过交互确认直接清理")
    args = parser.parse_args(argv)

    root = ROOT_DIR
    try:
        tag = args.tag or f"v{gh.read_version(root)}"
        plan = plan_rollback(tag, root)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("下一步：按上方提示处理后重新运行 just rollback。", file=sys.stderr)
        return 1

    lines = describe_plan(plan)
    if not lines:
        print(f"无需清理：未发现 {tag} 的本地标签、远端标签或草稿 Release。")
        print("下一步：如需发布，运行 just upload 创建并推送标签；若只是检查状态，可运行 just dryrun。")
        return 0

    print(f"将撤销 {tag} 尚未公开的发布内容：")
    for line in lines:
        print(f"  - {line}")
    print("不会改动 main 分支提交、Actions 运行记录以及本地 dist/。")
    if args.check:
        print("（--check 仅检查，未执行删除）")
        return 0

    if not args.yes:
        try:
            answer = input(f"{CONFIRM_PROMPT}: ").strip().lower()
        except EOFError, KeyboardInterrupt:
            answer = ""
        if answer not in {"y", "yes"}:
            print("已取消：未删除任何标签或草稿。")
            return 0

    try:
        done = execute_rollback(plan, root)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("下一步：按上方提示处理后重新运行 just rollback（会自动检查并清理剩余项）。", file=sys.stderr)
        return 1

    print(f"✓ 已撤销 {tag}：{'、'.join(done)}。")
    print("下一步：修复问题后重新运行 just upload 创建并推送标签；如需修改版本号，请先更新 version.py 与 CHANGELOG.md。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
