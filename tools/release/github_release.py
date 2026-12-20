"""发布辅助脚本共用的 git / gh 操作：标签校验、候选运行定位与 GitHub API 调用。

只依赖标准库，供 ``uv run --no-project`` 调用；测试通过替换 ``GH_COMMAND`` /
``GIT_COMMAND`` 与传入 ``root`` 在临时仓库里离线验证。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shared.config import ROOT_DIR  # noqa: E402

WORKFLOW_PATH = ".github/workflows/Release.yml"
DEFAULT_WAIT_INTERVAL = 10
DEFAULT_WAIT_ATTEMPTS = 180

GIT_COMMAND = ["git"]
GH_COMMAND = ["gh"]


def _run(
    command: list[str],
    *,
    root: Path | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=root or ROOT_DIR,
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def git(*args: str, root: Path | None = None) -> str:
    """在仓库根目录执行 git，失败时抛出带中文说明的 ValueError。"""
    result = _run([*GIT_COMMAND, *args], root=root)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit={result.returncode}"
        raise ValueError(f"git {' '.join(args)} 失败：{detail}")
    return result.stdout.strip()


def read_version(root: Path | None = None) -> str:
    """从 src/pytexmk/base/version.py 读取 __version__。"""
    version_file = (root or ROOT_DIR) / "src" / "pytexmk" / "base" / "version.py"
    if not version_file.exists():
        raise ValueError(f"版本文件不存在：{version_file}")
    match = re.search(r"__version__\s*=\s*['\"]([^'\"]+)['\"]", version_file.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"无法在 {version_file} 中找到 __version__")
    return match.group(1)


def ensure_clean_worktree(root: Path | None = None) -> None:
    status = git("status", "--porcelain", root=root)
    if status:
        raise ValueError("工作区存在未提交或未跟踪改动，请先提交、清理后再继续")


def repo_slug(root: Path | None = None) -> str:
    url = git("remote", "get-url", "origin", root=root)
    match = re.search(r"github\.com[:/]+(.+?)(?:\.git)?$", url)
    if not match:
        raise ValueError(f"无法从 origin 地址解析 GitHub 仓库：{url}")
    return match.group(1)


def current_tag(root: Path | None = None) -> str:
    """返回当前版本对应的标签，并确保本地标签存在且正好指向 HEAD。"""
    tag = f"v{read_version(root)}"
    try:
        tag_sha = git("rev-list", "-n", "1", tag, root=root)
    except ValueError as exc:
        raise ValueError(f"本地缺少标签 {tag}，请先完成 just upload 并推送标签") from exc
    head_sha = git("rev-parse", "HEAD", root=root)
    if tag_sha != head_sha:
        raise ValueError(f"当前 HEAD（{head_sha[:12]}）与标签 {tag}（{tag_sha[:12]}）不一致，请检出标签提交后再继续")
    return tag


def run_gh(args: list[str], *, input_text: str | None = None, root: Path | None = None) -> str:
    """调用 gh CLI，统一处理缺失、未登录与命令失败。"""
    try:
        result = _run([*GH_COMMAND, *args], root=root, input_text=input_text)
    except FileNotFoundError as exc:
        raise ValueError("未找到 gh 命令，请先安装 GitHub CLI 并执行 gh auth login") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit={result.returncode}"
        lowered = detail.lower()
        if "401" in detail or "authentication" in lowered or "auth login" in lowered:
            detail += "（请先执行 gh auth login）"
        raise ValueError(f"gh {' '.join(args[:2])} 失败：{detail}")
    return result.stdout.strip()


def gh_api(
    path: str,
    *,
    method: str | None = None,
    payload: dict | list | None = None,
    root: Path | None = None,
) -> dict | list:
    """调用 GitHub REST API（经 gh api，复用本机 gh 登录态）。"""
    args = ["api", path]
    if method is not None:
        args += ["--method", method]
    input_text = None
    if payload is not None:
        args += ["--input", "-"]
        input_text = json.dumps(payload, ensure_ascii=False)
    output = run_gh(args, input_text=input_text, root=root)
    return json.loads(output) if output else {}


def find_release(slug: str, tag: str, root: Path | None = None) -> dict:
    """查找标签对应的 Release（含未公开草稿）。

    GitHub REST 的 /releases/tags/{tag} 只返回已公开 Release，草稿会得到 404，
    因此失败时回退到列表接口（已登录且有仓库权限时列表包含草稿）。
    """
    try:
        release = gh_api(f"repos/{slug}/releases/tags/{tag}", root=root)
        if isinstance(release, dict):
            return release
    except ValueError:
        pass
    releases = gh_api(f"repos/{slug}/releases?per_page=100", root=root)
    for release in releases if isinstance(releases, list) else []:
        if release.get("tag_name") == tag:
            return release
    raise ValueError(f"未找到标签 {tag} 的 Release（含草稿）")


def _tag_runs(slug: str, root: Path | None = None) -> list[dict]:
    path = f"repos/{slug}/actions/workflows/Release.yml/runs?event=push&per_page=50"
    data = gh_api(path, root=root)
    return data.get("workflow_runs", []) if isinstance(data, dict) else []


def dispatch_runs(slug: str, root: Path | None = None) -> list[dict]:
    path = f"repos/{slug}/actions/workflows/Release.yml/runs?event=workflow_dispatch&per_page=50"
    data = gh_api(path, root=root)
    return data.get("workflow_runs", []) if isinstance(data, dict) else []


def _base_mismatches(run: dict, slug: str, tag: str, head_sha: str) -> list[str]:
    """检查运行是否属于本仓库同标签提交的 tag push 构建（不含成功状态）。"""
    repo = (run.get("head_repository") or {}).get("full_name")
    checks = {
        "工作流路径": run.get("path") == WORKFLOW_PATH,
        "触发事件为 tag push": run.get("event") == "push",
        "仓库一致": repo == slug,
        "提交一致": run.get("head_sha") == head_sha,
        "标签一致": run.get("head_branch") == tag,
    }
    return [name for name, ok in checks.items() if not ok]


def validate_candidate_run(run: dict, slug: str, tag: str, head_sha: str) -> None:
    """复核候选运行确实是本仓库同标签提交的成功 tag 构建。"""
    repo = (run.get("head_repository") or {}).get("full_name")
    status = run.get("status")
    conclusion = run.get("conclusion")
    checks = {
        "工作流路径": run.get("path") == WORKFLOW_PATH,
        "触发事件为 tag push": run.get("event") == "push",
        "仓库一致": repo == slug,
        "提交一致": run.get("head_sha") == head_sha,
        "标签一致": run.get("head_branch") == tag,
        "运行已成功": conclusion == "success",
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise ValueError(
            f"候选运行 #{run.get('id', '未知')} 校验失败（{'、'.join(failed)}）；"
            f"status={status or '未知'}，conclusion={conclusion or '未知'}"
        )


def run_jobs(slug: str, run_id: int, root: Path | None = None) -> list[dict]:
    """读取指定运行的 job 列表。"""
    data = gh_api(f"repos/{slug}/actions/runs/{run_id}/jobs?per_page=50", root=root)
    return data.get("jobs", []) if isinstance(data, dict) else []


def report_jobs(jobs: list[dict], *, log: Callable[[str], None] = print) -> bool:
    """打印 job 结论；存在失败 job 时返回 False。"""
    ok = True
    for job in jobs:
        conclusion = job.get("conclusion") or "?"
        mark = "[OK]" if conclusion == "success" else ("[--]" if conclusion == "skipped" else "[!!]")
        log(f"  {mark} {job.get('name')} -> {conclusion}")
        if conclusion not in {"success", "skipped"}:
            ok = False
    return ok


def _failed_job_names(slug: str, run_id: int, root: Path | None = None) -> list[str]:
    try:
        jobs = run_jobs(slug, run_id, root=root)
    except ValueError:
        return []
    return [str(job.get("name", "?")) for job in jobs if job.get("conclusion") not in {None, "success", "skipped"}]


def resolve_candidate_run(
    slug: str,
    tag: str,
    head_sha: str,
    run_id: int | None = None,
    *,
    wait: bool = True,
    interval: int = DEFAULT_WAIT_INTERVAL,
    attempts: int = DEFAULT_WAIT_ATTEMPTS,
    root: Path | None = None,
    log: Callable[[str], None] = print,
) -> dict:
    """按运行 ID 或标签成功构建记录定位候选运行。

    wait=True 时，若标签构建仍在排队/运行，会持续轮询直到出结果（成功返回；
    失败抛出带运行链接与失败 job 的 ValueError）；若尚未看到运行，也会等待工作流触发。
    """
    if run_id is not None:
        run = gh_api(f"repos/{slug}/actions/runs/{run_id}", root=root)
        if not isinstance(run, dict):
            raise ValueError(f"运行 #{run_id} 响应格式异常")
        validate_candidate_run(run, slug, tag, head_sha)
        return run

    max_attempts = max(attempts, 1)
    last_active_id: int | None = None
    for attempt in range(max_attempts):
        matching = [run for run in _tag_runs(slug, root) if not _base_mismatches(run, slug, tag, head_sha)]
        active = [run for run in matching if run.get("status") != "completed"]
        if active:
            newest = max(active, key=lambda item: int(item.get("id", 0)))
            newest_id = int(newest.get("id", 0))
            url = newest.get("html_url", "")
            if not wait:
                raise ValueError(
                    f"标签 {tag} 的 Release 构建仍在进行中（{newest.get('status') or '未知'}）：{url or '请到 Actions 查看'}；"
                    "请稍后重新运行 just download"
                )
            if last_active_id != newest_id:
                log(f"标签 {tag} 的 Release 构建仍在进行中（{newest.get('status') or '未知'}）：{url}")
                log("等待构建结束…（失败会立即给出日志链接与失败 job）")
                last_active_id = newest_id
            if attempt + 1 < max_attempts:
                time.sleep(interval)
            continue

        successes = [run for run in matching if run.get("conclusion") == "success"]
        if successes:
            return max(successes, key=lambda item: int(item.get("id", 0)))

        if matching:
            newest = max(matching, key=lambda item: int(item.get("id", 0)))
            url = newest.get("html_url", "")
            failed = _failed_job_names(slug, int(newest.get("id", 0)), root=root)
            detail = f"，失败 job：{'、'.join(failed)}" if failed else ""
            raise ValueError(
                f"标签 {tag} 的 Release 构建未成功（conclusion={newest.get('conclusion') or '未知'}{detail}）："
                f"{url or '请到 Actions 查看'}；请查看日志修复后重试，或运行 just rollback 撤销标签与草稿"
            )

        if wait and attempt + 1 < max_attempts:
            if last_active_id != 0:
                log(f"尚未看到标签 {tag} 的 Release 构建运行，等待工作流触发…")
                last_active_id = 0
            time.sleep(interval)
            continue
        raise ValueError(
            f"未找到标签 {tag} 对应的成功 Release 构建运行；"
            "请确认标签已推送且 Actions 构建完成，或通过 --run-id 指定运行 ID"
        )

    raise ValueError(
        f"等待标签 {tag} 的 Release 构建超时；请到 Actions 页面确认："
        f"https://github.com/{slug}/actions/workflows/Release.yml"
    )


def find_candidate_run(slug: str, tag: str, head_sha: str, run_id: int | None = None, root: Path | None = None) -> dict:
    """按运行 ID 或标签成功构建记录定位候选运行（不等待进行中的构建）。"""
    return resolve_candidate_run(slug, tag, head_sha, run_id, wait=False, attempts=1, root=root)


def wait_for_dispatch_run(
    slug: str,
    head_sha: str,
    known_ids: set[int],
    interval: int,
    *,
    root: Path | None = None,
    attempts: int = 30,
) -> dict:
    """等待刚触发的 workflow_dispatch 晋升运行出现在列表里。"""
    for _ in range(max(attempts, 1)):
        for run in dispatch_runs(slug, root=root):
            if int(run.get("id", 0)) in known_ids:
                continue
            if (
                run.get("event") == "workflow_dispatch"
                and run.get("head_sha") == head_sha
                and run.get("path") == WORKFLOW_PATH
            ):
                return run
        time.sleep(interval)
    raise ValueError(f"已触发工作流，但未在等待时间内定位本次运行；请前往 https://github.com/{slug}/actions 确认")


def wait_for_completion(
    slug: str,
    run: dict,
    interval: int,
    *,
    root: Path | None = None,
    max_attempts: int = 180,
) -> tuple[dict, list[dict]]:
    """轮询运行直到完成，返回 (运行详情, job 列表)。"""
    for _ in range(max(max_attempts, 1)):
        detail = gh_api(f"repos/{slug}/actions/runs/{run['id']}", root=root)
        if isinstance(detail, dict) and detail.get("status") == "completed":
            jobs = run_jobs(slug, int(run["id"]), root=root)
            return detail, jobs
        time.sleep(interval)
    raise ValueError(f"运行仍在进行中，请到 Actions 查看：{run.get('html_url', '')}")
