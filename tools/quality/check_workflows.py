"""离线校验 .github 下的 workflow / composite action 配置与发布流程不变量。

只依赖标准库，可离线运行（不访问 GitHub API）：

* 语法层面的基本检查：YAML 不使用 tab 缩进、顶层包含 name/on/jobs、job id 不重复；
* 引用检查：``uses: ./.github/workflows/X.yml`` 必须存在且声明 ``workflow_call``，
  本地 composite action 必须存在，外部 action 必须带 ``@ref``；
* 发布流程不变量（两段式发布）：
    - 只有 Release.yml 由 ``push: tags`` 触发；
    - 构建 job 全部经 ``workflow_call`` 可复用工作流调用；
    - ``stage-release`` 只创建草稿（含 ``--draft``）；
    - ``publish-to-pypi`` 只定义在 Release.yml、只在 ``workflow_dispatch`` 晋升时运行、
      使用 ``pypi`` 环境与 OIDC（``id-token: write``）——保持 PyPI 可信发布绑定；
    - 每个 ``actions/checkout`` 都带 ``persist-credentials: false``；
* 若本机装有 ``actionlint``，额外调用一次做完整 lint（否则提示由 CI 的 workflow-lint 兜底）。

退出码：0 全部通过；1 存在不通过项。
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

USES_RE = re.compile(r"^\s*uses:\s*([^\s#]+)\s*$")
LOCAL_WORKFLOW_RE = re.compile(r"^\./\.github/workflows/([A-Za-z0-9._-]+)$")
LOCAL_ACTION_RE = re.compile(r"^\./\.github/actions/([A-Za-z0-9._-]+)")
EXTERNAL_USES_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@.+$")
TAG_TRIGGER_RE = re.compile(r"^\s+tags:\s*\[?.*$")
JOB_ID_RE = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.passed = 0

    def check(self, ok: bool, message: str) -> None:
        if ok:
            self.passed += 1
        else:
            self.errors.append(message)
            print(f"✗ {message}")


def _workflow_files(github_dir: Path) -> list[Path]:
    files: list[Path] = []
    for pattern in ("*.yml", "*.yaml"):
        files.extend(sorted((github_dir / "workflows").glob(pattern)))
    return files


def _action_files(github_dir: Path) -> list[Path]:
    files: list[Path] = []
    for pattern in ("*/action.yml", "*/action.yaml"):
        files.extend(sorted((github_dir / "actions").glob(pattern)))
    return files


def _job_block(text: str, job_id: str) -> str | None:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line == f"  {job_id}:"), None)
    if start is None:
        return None
    end = len(lines)
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line) or (line and not line.startswith(" ")):
            end = i
            break
    return "\n".join(lines[start:end])


def check_file_basics(path: Path, report: Report) -> str:
    text = path.read_text(encoding="utf-8")
    rel = path.name
    report.check("\t" not in text, f"{rel}: 使用了 tab 缩进（YAML 不允许）")
    if path.parent.name == "workflows":
        for key in ("name:", "on:", "jobs:"):
            report.check(
                any(line.startswith(key) for line in text.splitlines()),
                f"{rel}: 缺少顶层 {key}",
            )
        job_ids = [m.group(1) for line in text.splitlines() if (m := JOB_ID_RE.match(line))]
        report.check(len(job_ids) == len(set(job_ids)), f"{rel}: job id 重复")
    return text


def check_uses(path: Path, text: str, github_dir: Path, report: Report) -> None:
    rel = path.name
    for line in text.splitlines():
        match = USES_RE.match(line)
        if not match:
            continue
        value = match.group(1)
        if value.startswith("docker://"):
            continue
        if value.startswith("./"):
            wf_match = LOCAL_WORKFLOW_RE.match(value)
            if wf_match:
                target = github_dir / "workflows" / wf_match.group(1)
                report.check(target.is_file(), f"{rel}: 本地工作流不存在 {value}")
                if target.is_file():
                    report.check(
                        "workflow_call" in target.read_text(encoding="utf-8"),
                        f"{rel}: {value} 缺少 on: workflow_call",
                    )
                continue
            action_match = LOCAL_ACTION_RE.match(value)
            report.check(
                bool(action_match) and any((github_dir / "actions" / action_match.group(1)).glob("action.y*ml")),
                f"{rel}: 本地 action 不存在 {value}",
            )
            continue
        report.check(bool(EXTERNAL_USES_RE.match(value)), f"{rel}: 外部 uses 未钉版本引用：{value}")


def check_checkout_pins(path: Path, text: str, report: Report) -> None:
    uses_checkout = sum(1 for line in text.splitlines() if USES_RE.match(line) and "actions/checkout@" in line)
    pins = text.count("persist-credentials: false")
    report.check(pins >= uses_checkout, f"{path.name}: {uses_checkout} 处 actions/checkout 未全部设置 persist-credentials: false")


def check_shared_invariants(github_dir: Path, texts: dict[Path, str], report: Report) -> None:
    workflows = {path.name: text for path, text in texts.items() if path.parent.name == "workflows"}
    for name, text in workflows.items():
        has_tag_trigger = any(TAG_TRIGGER_RE.match(line) for line in text.splitlines())
        if name == "Release.yml":
            report.check(has_tag_trigger, "Release.yml: 缺少 push: tags 触发")
        else:
            report.check(not has_tag_trigger, f"{name}: 只有 Release.yml 允许 push: tags 触发")

    release = workflows.get("Release.yml")
    report.check(release is not None, "缺少 Release.yml")
    if release is None:
        return
    for job_id in ("build-package", "build-binary", "build-binary-linux"):
        block = _job_block(release, job_id)
        report.check(block is not None, f"Release.yml: 缺少 {job_id} job")
        if block is not None:
            report.check(
                "uses: ./.github/workflows/" in block,
                f"Release.yml: {job_id} 应通过 workflow_call 可复用工作流调用",
            )
    stage = _job_block(release, "stage-release")
    report.check(stage is not None and "--draft" in stage, "Release.yml: stage-release 应只创建草稿 Release（含 --draft）")
    report.check(
        stage is not None and "github.event_name == 'push'" in stage,
        "Release.yml: stage-release 应只在 tag push 时运行",
    )
    promote_block = _job_block(release, "promote-release")
    report.check(promote_block is not None, "Release.yml: 缺少 promote-release job")
    if promote_block is not None:
        report.check(
            "github.event_name == 'workflow_dispatch' && !inputs.dry_run" in promote_block,
            "Release.yml: promote-release 应只在 workflow_dispatch 且 dry_run=false 时运行",
        )
        report.check("--draft=false" in promote_block, "Release.yml: promote-release 应公开草稿（--draft=false）")
        report.check(
            "verify-manifest" in promote_block,
            "Release.yml: promote-release 应按候选清单复核草稿资产（verify-manifest）",
        )
    pypi = _job_block(release, "publish-to-pypi")
    report.check(pypi is not None, "Release.yml: 缺少 publish-to-pypi job")
    if pypi is not None:
        report.check(
            "github.event_name == 'workflow_dispatch'" in pypi,
            "Release.yml: publish-to-pypi 只能在晋升（workflow_dispatch）时运行，tag push 不得直接发布",
        )
        report.check("name: pypi" in pypi, "Release.yml: publish-to-pypi 必须使用 pypi 环境")
        report.check("id-token: write" in pypi, "Release.yml: publish-to-pypi 必须保留 id-token: write（可信发布）")
    for name, text in workflows.items():
        if name == "Release.yml":
            continue
        report.check(_job_block(text, "publish-to-pypi") is None, f"{name}: publish-to-pypi 只能定义在 Release.yml")

    ci = workflows.get("CI.yml")
    report.check(ci is not None, "缺少 CI.yml")
    if ci is not None:
        report.check(_job_block(ci, "workflow-lint") is not None, "CI.yml: 缺少 workflow-lint job（actionlint）")
        report.check("actionlint" in ci, "CI.yml: workflow-lint 应运行 actionlint")
        report.check(".python-version" in ci, "CI.yml: 应读取 .python-version 固定 Python 版本")


def run_actionlint(files: list[Path], report: Report) -> None:
    exe = shutil.which("actionlint")
    if exe is None:
        print("ℹ 未发现本机 actionlint，跳过外部 lint（CI 的 workflow-lint job 会执行 actionlint）。")
        return
    proc = subprocess.run([exe, *[str(path) for path in files]], capture_output=True, text=True, check=False)
    if proc.returncode == 0:
        report.passed += 1
        print(f"✓ actionlint（{len(files)} 个 workflow）")
    else:
        detail = (proc.stdout + proc.stderr).strip()
        report.errors.append("actionlint 未通过")
        print(detail)
        print("✗ actionlint 未通过")


def run(github_dir: Path, *, use_actionlint: bool = True) -> Report:
    report = Report()
    wf_files = _workflow_files(github_dir)
    action_files = _action_files(github_dir)
    if not wf_files:
        report.errors.append(f"{github_dir / 'workflows'} 下没有 workflow 文件")
    texts: dict[Path, str] = {}
    for path in [*wf_files, *action_files]:
        text = check_file_basics(path, report)
        texts[path] = text
        check_uses(path, text, github_dir, report)
        check_checkout_pins(path, text, report)
    check_shared_invariants(github_dir, texts, report)
    if use_actionlint and wf_files:
        run_actionlint(wf_files, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-dir", type=Path, default=REPO_ROOT / ".github", help=".github 目录")
    parser.add_argument("--no-actionlint", action="store_true", help="即使本机有 actionlint 也不调用")
    args = parser.parse_args(argv)

    report = run(args.github_dir, use_actionlint=not args.no_actionlint)
    if report.errors:
        print(f"\nworkflow 校验未通过：{len(report.errors)} 项")
        return 1
    print(f"✓ workflow 校验通过（{report.passed} 项检查）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
