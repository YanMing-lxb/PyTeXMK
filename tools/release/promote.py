"""复核 tag 构建候选与草稿 Release，并触发 Release.yml 晋升发布（公开草稿 → WinGet → PyPI）。

发布第 5 步：在 ``just upload`` 推送标签、确认草稿生成后运行（可选先 ``just download``
本地核对资产）。脚本会：

1. 校验工作区干净、当前 HEAD 正好位于版本标签上；
2. 复核标签构建运行（工作流路径、tag push 事件、仓库、提交、标签、成功结论）；
3. 查找标签对应的 GitHub Release（草稿或已公开）；
4. 以 ``workflow_dispatch`` 触发 ``Release.yml``（``dry_run=false``，传入候选运行 ID），
   远端复核候选提交与资产哈希后公开草稿，再依次提交 WinGet 与发布 PyPI；
5. 默认跟踪到运行结束并打印各 job 结论（``--no-watch`` 可只触发）。

用法：
    uv run --no-project python tools/release/promote.py
    uv run --no-project python tools/release/promote.py --no-watch
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from release import github_release as gh  # noqa: E402
from shared.config import ROOT_DIR  # noqa: E402

CONFIRM_PROMPT = "是否继续？输入 y 回车确认，输入 n 或直接回车取消 (y/N)"


def _confirm() -> bool:
    try:
        answer = input(f"{CONFIRM_PROMPT}: ").strip().lower()
    except EOFError, KeyboardInterrupt:
        return False
    return answer in {"y", "yes"}


def promote(
    tag: str,
    slug: str,
    head_sha: str,
    run: dict,
    *,
    root: Path | None = None,
    winget_auto_submit: bool = True,
    interval: int = gh.DEFAULT_WAIT_INTERVAL,
    watch: bool = True,
) -> dict:
    root = root or ROOT_DIR
    try:
        release = gh.find_release(slug, tag, root=root)
    except ValueError as exc:
        raise ValueError(
            f"未找到标签 {tag} 的草稿 Release；请确认 just upload 后 Release 工作流已成功生成草稿（{exc}）"
        ) from exc
    if release.get("draft") is not True:
        print(f"提示：Release {tag} 已公开，将复核候选并补齐缺失的 WinGet / PyPI 发布。")

    known_ids: set[int] = set()
    if watch:
        known_ids = {int(item.get("id", 0)) for item in gh.dispatch_runs(slug, root=root)}

    payload = {
        "ref": tag,
        "inputs": {
            "dry_run": "false",
            "winget_auto_submit": "true" if winget_auto_submit else "false",
            "candidate_run_id": str(run["id"]),
        },
    }
    try:
        gh.gh_api(f"repos/{slug}/actions/workflows/Release.yml/dispatches", method="POST", payload=payload, root=root)
    except ValueError as exc:
        raise ValueError(f"触发 Release.yml 晋升运行失败（需要 actions:write 权限的 gh 登录）：{exc}") from exc

    print(f"已触发 Release.yml 晋升运行：tag={tag}，候选运行 #{run['id']}（{run.get('html_url', '')}）")
    if not watch:
        print(f"请在 Actions 查看：https://github.com/{slug}/actions/workflows/Release.yml")
        return {}

    new_run = gh.wait_for_dispatch_run(slug, head_sha, known_ids, interval, root=root)
    print(f"晋升运行地址：{new_run.get('html_url', '')}")
    print("等待复核候选、公开草稿、提交 WinGet 与发布 PyPI 结束…")
    detail, jobs = gh.wait_for_completion(slug, new_run, interval, root=root)
    print(f"结论：{detail.get('conclusion')}（{new_run.get('html_url', '')}）")
    jobs_ok = gh.report_jobs(jobs)
    if detail.get("conclusion") != "success" or not jobs_ok:
        raise ValueError(f"晋升运行未成功，请查看日志：{new_run.get('html_url', '')}")
    return detail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=int, default=gh.DEFAULT_WAIT_INTERVAL, help="跟踪运行时的轮询间隔秒数")
    parser.add_argument("--no-watch", action="store_true", help="触发后立即返回，不跟踪运行结果")
    parser.add_argument("--no-winget-submit", action="store_true", help="不自动提交 winget-pkgs PR（回退到手动 fork 分支）")
    parser.add_argument("--yes", action="store_true", help="跳过交互确认，直接触发晋升")
    args = parser.parse_args(argv)

    root = ROOT_DIR
    try:
        gh.ensure_clean_worktree(root=root)
        tag = gh.current_tag(root=root)
        slug = gh.repo_slug(root=root)
        head_sha = gh.git("rev-parse", "HEAD", root=root)
        run = gh.find_candidate_run(slug, tag, head_sha, root=root)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        print(
            "下一步：按上方提示处理后重新运行 just promote；若刚上传尚未等构建结束，先运行 just download 等待并核对候选。",
            file=sys.stderr,
        )
        print(
            "        若草稿尚未公开且决定放弃本次发布，运行 just rollback 可撤销本地/远端标签并删除草稿 Release。",
            file=sys.stderr,
        )
        return 1

    if not args.yes and sys.stdin.isatty() and not _confirm():
        print("已取消：未触发晋升发布。")
        return 0

    try:
        promote(
            tag,
            slug,
            head_sha,
            run,
            root=root,
            winget_auto_submit=not args.no_winget_submit,
            interval=args.interval,
            watch=not args.no_watch,
        )
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        print(
            "下一步：按上方日志链接排查失败 job；修复后重新运行 just promote（已公开的 Release 只会补齐缺失内容）。",
            file=sys.stderr,
        )
        print(
            "        若草稿尚未公开且决定放弃本次发布，运行 just rollback 可撤销本地/远端标签并删除草稿 Release。",
            file=sys.stderr,
        )
        return 1

    print(f"✓ {tag} 晋升发布完成。")
    if args.no_watch:
        print("下一步：等待远端运行结束后，在 GitHub Release、PyPI 与 WinGet PR 核对发布结果。")
    else:
        print("下一步：在 GitHub Release 与 PyPI 核对发布产物，并确认 WinGet PR 状态；如需本地试装可运行 just inswhl。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
