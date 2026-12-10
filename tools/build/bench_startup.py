"""测量 PyTeXMK 各入口的启动耗时（源码模式或 onedir 冻结产物）。

只依赖标准库：基准脚本本身不能引入 rich 等运行时依赖，否则会污染被测进程的
文件缓存与导入状态。输出 Markdown 表格，可直接贴进 docs/启动性能基线.md。

用法：
    uv run python tools/build/bench_startup.py                 # 自动选择产物或源码
    uv run python tools/build/bench_startup.py --target source
    uv run python tools/build/bench_startup.py --target dist/pytexmk/pytexmk.exe
    uv run python tools/build/bench_startup.py --runs 20 --json build/bench/startup.json

测量口径：
    · 每个命令先跑 --warmup 次并丢弃，再跑 --runs 次；
    · 计时只包住子进程本身（subprocess.run），不含临时目录准备；
    · 报告 min / median / p90，跨阶段比较只看 median。
"""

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

#: (展示名, 参数, 是否需要可写的项目目录)
COMMANDS = [
    ("--version", ["--version"], False),
    ("--help", ["--help"], False),
    ("-i", ["-i"], True),
    ("-ls", ["-ls"], True),
    ("-sc", ["-sc"], False),
]

MAIN_TEX = "\\documentclass{article}\n\\begin{document}bench\\end{document}\n"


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
        }
    )
    # 不指定时沿用系统语言（中文）；指定 en 用于核对英文 .mo 路径。
    if language:
        env["LANGUAGE"] = language
    else:
        env.pop("LANGUAGE", None)
    return env


def prepare_project(workdir: Path) -> None:
    """构造一个最小可扫描项目：-i / -ls 需要项目根与主文件。"""
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "main.tex").write_text(MAIN_TEX, encoding="utf-8")
    sub = workdir / "sub"
    sub.mkdir(exist_ok=True)
    (sub / "main.tex").write_text(MAIN_TEX, encoding="utf-8")


def command_line(target: Path | None, args: list[str]) -> list[str]:
    if target is None:
        return [sys.executable, "-m", "pytexmk", *args]
    return [str(target), *args]


def run_once(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> float:
    start = time.perf_counter()
    result = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    elapsed = time.perf_counter() - start
    if result.returncode != 0:
        raise SystemExit(
            f"命令失败（exit {result.returncode}）：{' '.join(cmd)}\n"
            f"stdout:\n{result.stdout.decode('utf-8', 'replace')}\n"
            f"stderr:\n{result.stderr.decode('utf-8', 'replace')}"
        )
    return elapsed * 1000.0


def percentile(values: list[float], ratio: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * ratio)))
    return ordered[index]


def bench(target: Path | None, runs: int, warmup: int, language: str | None, timeout: int) -> list[dict]:
    rows = []
    with tempfile.TemporaryDirectory(prefix="pytexmk-bench-") as tmp:
        base = Path(tmp)
        home = base / "home"
        home.mkdir()
        env = build_env(home, language)
        for name, args, needs_project in COMMANDS:
            cwd = base / f"case-{name.strip('-') or 'version'}"
            cwd.mkdir()
            if needs_project:
                prepare_project(cwd)
            cmd = command_line(target, args)
            for _ in range(warmup):
                run_once(cmd, cwd, env, timeout)
            samples = [run_once(cmd, cwd, env, timeout) for _ in range(runs)]
            rows.append(
                {
                    "command": name,
                    "runs": runs,
                    "min_ms": round(min(samples), 1),
                    "median_ms": round(statistics.median(samples), 1),
                    "p90_ms": round(percentile(samples, 0.9), 1),
                }
            )
    return rows


def render_markdown(target: Path | None, rows: list[dict]) -> str:
    mode = f"onedir 产物 `{target}`" if target else "源码模式 `python -m pytexmk`"
    lines = [
        f"- 测量对象：{mode}",
        f"- 环境：Python {sys.version.split()[0]} / {sys.platform}",
        "",
        "| 命令 | 次数 | min (ms) | median (ms) | p90 (ms) |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            f"| `{row['command']}` | {row['runs']} | {row['min_ms']} | {row['median_ms']} | {row['p90_ms']} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="测量 PyTeXMK 启动耗时")
    parser.add_argument(
        "--target",
        default="auto",
        help="auto（默认，有 dist 产物则测产物）/ source / 显式 exe 路径",
    )
    parser.add_argument("--runs", type=int, default=10, help="每命令计时次数（默认 10）")
    parser.add_argument("--warmup", type=int, default=2, help="丢弃的前置次数（默认 2）")
    parser.add_argument("--language", default=None, help="LANGUAGE 环境变量，如 en；默认不设置")
    parser.add_argument("--timeout", type=int, default=60, help="单次超时秒数")
    parser.add_argument("--json", help="把结果写成 JSON 文件")
    args = parser.parse_args()

    if args.target == "auto":
        target = default_target()
    elif args.target == "source":
        target = None
    else:
        target = Path(args.target)
        if not target.is_file():
            parser.error(f"目标不存在：{target}")

    rows = bench(target, args.runs, args.warmup, args.language, args.timeout)
    markdown = render_markdown(target, rows)
    print(markdown)

    if args.json:
        payload = {
            "target": str(target) if target else "source",
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "language": args.language,
            "runs": args.runs,
            "warmup": args.warmup,
            "results": rows,
        }
        json_path = Path(args.json)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
