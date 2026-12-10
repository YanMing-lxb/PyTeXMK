"""测量 ``-ap --jobs`` 批量编译的固定开销，并给出 worker 池决策所需数据。

脚本只依赖标准库；被测项目在临时目录中生成，不会读取用户级配置。
计时口径与 ``tools/build/bench_startup.py`` 一致：先丢弃 warmup 次，再取
median，时间只包住子进程本身。

用法：
    uv run python tools/build/bench_batch.py --projects 3,5,10 --jobs 1,2,4
    uv run python tools/build/bench_batch.py --target dist/pytexmk/pytexmk.exe --mode force
    uv run python tools/build/bench_batch.py --probe-only
    uv run python tools/build/bench_batch.py --watch-snapshot --projects 3

``--probe-only`` 不执行真实 TeX 编译，只测 ``--version`` / ``-ls``，适合没有
TeX 的环境；它不能替代完整批量基准。``--watch-snapshot`` 直接调用
``cli_watch._snapshot()``，用于判断是否需要进一步收敛 watch 扫描。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
MAIN_TEX = "\\documentclass{article}\n\\begin{document}\nbench\n\\end{document}\n"


def default_target() -> Path | None:
    """存在 onedir 产物时返回 exe 路径，否则返回 None（走源码模式）。"""
    exe = ROOT_DIR / "dist" / "pytexmk" / ("pytexmk.exe" if os.name == "nt" else "pytexmk")
    return exe if exe.is_file() else None


def build_env(home: Path, language: str | None) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "NO_COLOR": "1",
            "COLUMNS": "120",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            # 源码模式从临时项目目录启动时必须能找到 src/；冻结模式无影响。
            "PYTHONPATH": str(ROOT_DIR / "src") + os.pathsep + env.get("PYTHONPATH", ""),
        }
    )
    if language:
        env["LANGUAGE"] = language
    else:
        env.pop("LANGUAGE", None)
    return env


def write_project(root: Path, subprojects: int) -> None:
    """生成根项目 + 指定数量的最小子项目。"""
    root.mkdir(parents=True, exist_ok=False)
    (root / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
    entries: list[str] = []
    for index in range(1, subprojects + 1):
        name = f"sub-{index:02d}"
        folder = root / name
        folder.mkdir()
        (folder / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
        entries.append(f'{name} = "{name}/main.tex"')
    (root / ".pytexmkrc").write_text(
        "[subprojects]\n" + "\n".join(entries) + "\n",
        encoding="utf-8",
    )


def command_line(target: Path | None, args: list[str]) -> list[str]:
    if target is None:
        return [sys.executable, "-m", "pytexmk", *args]
    return [str(target), *args]


def run_once(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout: int,
) -> float:
    started = time.perf_counter()
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    elapsed = (time.perf_counter() - started) * 1000.0
    if result.returncode != 0:
        tail = (result.stdout or "")[-4000:]
        raise SystemExit(
            f"命令失败（exit {result.returncode}）：{' '.join(command)}\n"
            f"stdout/stderr tail:\n{tail}"
        )
    return elapsed


def measure(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    runs: int,
    warmup: int,
    timeout: int,
) -> dict[str, float | int]:
    for _ in range(warmup):
        run_once(command, cwd, env, timeout)
    samples = [run_once(command, cwd, env, timeout) for _ in range(runs)]
    ordered = sorted(samples)
    p90_index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * 0.9)))
    return {
        "runs": runs,
        "min_ms": round(min(samples), 1),
        "median_ms": round(statistics.median(samples), 1),
        "p90_ms": round(ordered[p90_index], 1),
    }


def batch_args(jobs: int, mode: str) -> list[str]:
    args = ["-ap", "--jobs", str(jobs)]
    if mode == "force":
        args.append("-f")
    return args


def measure_probes(
    target: Path | None,
    project: Path,
    env: dict[str, str],
    *,
    runs: int,
    warmup: int,
    timeout: int,
) -> dict[str, dict[str, float | int]]:
    return {
        "--version": measure(
            command_line(target, ["--version"]),
            project,
            env,
            runs=runs,
            warmup=warmup,
            timeout=timeout,
        ),
        "-ls": measure(
            command_line(target, ["-ls"]),
            project,
            env,
            runs=runs,
            warmup=warmup,
            timeout=timeout,
        ),
    }


def measure_watch_snapshot(project: Path, runs: int) -> dict[str, float | int]:
    """测量当前 watch 快照成本；只读调用，不触发编译。"""
    sys.path.insert(0, str(ROOT_DIR / "src"))
    from pytexmk.cli.cli_watch import _snapshot

    samples = []
    for _ in range(runs):
        started = time.perf_counter()
        _snapshot(project)
        samples.append((time.perf_counter() - started) * 1000.0)
    ordered = sorted(samples)
    p90_index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * 0.9)))
    return {
        "runs": runs,
        "median_ms": round(statistics.median(samples), 2),
        "p90_ms": round(ordered[p90_index], 2),
    }


def render_markdown(payload: dict) -> str:
    target = payload["target"]
    mode = "onedir 产物" if target != "source" else "源码模式"
    lines = [
        f"- 测量对象：{mode}",
        f"- Python：{payload['python']} / {payload['platform']}",
        f"- 模式：{payload['mode']}；项目数为子项目数（根项目另计）",
        "",
        "| 子项目数 | jobs | 次数 | min (ms) | median (ms) | p90 (ms) | 启动占比下界 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in payload["results"]:
        share = row.get("startup_share_lower_pct")
        share_text = "—" if share is None else f"{share}%"
        lines.append(
            f"| {row['projects']} | {row['jobs']} | {row['runs']} | "
            f"{row['min_ms']} | {row['median_ms']} | {row['p90_ms']} | "
            f"{share_text} |"
        )
    probes = payload.get("probes") or {}
    if probes:
        lines.extend(
            [
                "",
                "探针：",
                f"- `--version` median：{probes['--version']['median_ms']} ms",
                f"- `-ls` median：{probes['-ls']['median_ms']} ms",
            ]
        )
    watch = payload.get("watch_snapshot")
    if watch:
        lines.append(f"- watch `_snapshot()` median：{watch['median_ms']} ms（p90 {watch['p90_ms']} ms）")
    if payload.get("probe_only"):
        lines.append("- 当前为 `--probe-only`：没有执行真实 TeX 批量编译。")
    return "\n".join(lines)


def parse_int_list(text: str) -> list[int]:
    values = [part.strip() for part in text.split(",") if part.strip()]
    if not values:
        raise argparse.ArgumentTypeError("至少提供一个整数")
    try:
        parsed = [int(value) for value in values]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    if any(value <= 0 for value in parsed):
        raise argparse.ArgumentTypeError("数值必须为正整数")
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description="测量 PyTeXMK -ap 批量编译固定开销")
    parser.add_argument(
        "--target",
        default="auto",
        help="auto（默认，有 dist 产物则测产物）/ source / 显式 exe 路径",
    )
    parser.add_argument("--projects", type=parse_int_list, default=[3, 5, 10], help="子项目数，逗号分隔")
    parser.add_argument("--jobs", type=parse_int_list, default=[1, 2, 4], help="并发数，逗号分隔")
    parser.add_argument("--mode", choices=("cache", "force"), default="cache", help="cache：复用构建状态；force：每次 -f")
    parser.add_argument("--runs", type=int, default=10, help="每个组合计时次数（默认 10）")
    parser.add_argument("--warmup", type=int, default=2, help="丢弃的前置次数（默认 2）")
    parser.add_argument("--timeout", type=int, default=300, help="单次超时秒数（默认 300）")
    parser.add_argument("--language", default=None, help="LANGUAGE 环境变量，如 en；默认不设置")
    parser.add_argument("--probe-only", action="store_true", help="只测 --version / -ls，不执行批量编译")
    parser.add_argument("--watch-snapshot", action="store_true", help="额外测量 _snapshot() 的耗时")
    parser.add_argument("--json", help="把结果写成 JSON 文件")
    args = parser.parse_args()

    if args.runs <= 0 or args.warmup < 0:
        parser.error("--runs 必须大于 0，--warmup 不能为负数")

    if args.target == "auto":
        target = default_target()
    elif args.target == "source":
        target = None
    else:
        target = Path(args.target)
        if not target.is_file():
            parser.error(f"目标不存在：{target}")

    payload: dict = {
        "target": str(target) if target else "source",
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "language": args.language,
        "mode": args.mode,
        "projects": args.projects,
        "jobs": args.jobs,
        "runs": args.runs,
        "warmup": args.warmup,
        "results": [],
        "probes": {},
        "watch_snapshot": None,
        "probe_only": args.probe_only,
    }

    try:
        with tempfile.TemporaryDirectory(prefix="pytexmk-batch-bench-") as tmp:
            base = Path(tmp)
            home = base / "home"
            home.mkdir()
            env = build_env(home, args.language)
            first_project: Path | None = None

            for project_count in args.projects:
                project = base / f"project-{project_count}"
                write_project(project, project_count)
                if first_project is None:
                    first_project = project

                if not args.probe_only:
                    for jobs in args.jobs:
                        stats = measure(
                            command_line(target, batch_args(jobs, args.mode)),
                            project,
                            env,
                            runs=args.runs,
                            warmup=args.warmup,
                            timeout=args.timeout,
                        )
                        stats.update({"projects": project_count, "jobs": jobs})
                        payload["results"].append(stats)

            assert first_project is not None
            probe_runs = max(1, min(args.runs, 5))
            payload["probes"] = measure_probes(
                target,
                first_project,
                env,
                runs=probe_runs,
                warmup=args.warmup,
                timeout=args.timeout,
            )
            if args.watch_snapshot:
                payload["watch_snapshot"] = measure_watch_snapshot(first_project, max(1, args.runs))

            # 串行 -ap 在主进程内依次调用 run_workflow，没有子进程启动开销；
            # 只有 jobs>1 才计算 version/-ls 两个口径的固定开销占比。
            version_ms = float(payload["probes"]["--version"]["median_ms"])
            ls_ms = float(payload["probes"]["-ls"]["median_ms"])
            for row in payload["results"]:
                if int(row["jobs"]) <= 1:
                    row["startup_share_lower_pct"] = None
                    row["startup_share_upper_pct"] = None
                    continue
                targets = int(row["projects"]) + 1
                batch_ms = float(row["median_ms"])
                row["startup_share_lower_pct"] = round(targets * version_ms / batch_ms * 100.0, 1)
                row["startup_share_upper_pct"] = round(targets * ls_ms / batch_ms * 100.0, 1)
    except subprocess.TimeoutExpired as exc:
        print(f"基准超时：{exc}", file=sys.stderr)
        return 1

    markdown = render_markdown(payload)
    print(markdown)
    if args.json:
        json_path = Path(args.json)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
