"""PyTeXMK 微基准：源枚举与日志尾读的纯 Python 开销。

只测不依赖 TeX 的路径，给“跳过编译/清理/打包”这类高频操作一条可重复的
基线。默认在临时工程上跑，避免把仓库自身的文件数带进结果；输出 JSON，
便于 CI 或人工复测对比 median。

用法::

    uv run python tools/quality/bench_micro.py --repeat 7
    uv run python tools/quality/bench_micro.py --json .bench/micro.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from pytexmk.cli.batch_io import tail_file  # noqa: E402
from pytexmk.core.shared.deps import iter_source_files, iter_tex_sources  # noqa: E402

_CHAPTERS = 120
_LOG_LINES = 40_000


def _build_project(root: Path) -> None:
    """构造接近真实论文仓库的最小树：多章、图片、文献、产物与子项目。"""
    (root / ".git").mkdir()
    (root / ".git" / "ignored.tex").write_text("x", encoding="utf-8")
    (root / "Build").mkdir()
    (root / "Build" / "main.tex").write_text("x", encoding="utf-8")
    (root / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    (root / "refs.bib").write_text("@article{k,title={t}}\n", encoding="utf-8")
    (root / "custom.sty").write_text("% style\n", encoding="utf-8")
    (root / "figures").mkdir()
    for index in range(_CHAPTERS):
        chapter = root / "chapters" / f"ch{index:03d}"
        chapter.mkdir(parents=True)
        (chapter / f"ch{index:03d}.tex").write_text("text\n", encoding="utf-8")
        (chapter / f"fig{index:03d}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    sibling = root / "Sibling"
    sibling.mkdir()
    (sibling / ".pytexmkrc").write_text("", encoding="utf-8")
    (sibling / "main.tex").write_text("x", encoding="utf-8")
    (sibling / "refs.bib").write_text("x", encoding="utf-8")


def _build_log(root: Path) -> Path:
    path = root / "main.log"
    line = "This is a harmless log line for tail_file benchmarking.\n"
    path.write_text(line * _LOG_LINES, encoding="utf-8")
    return path


def _measure(operation, *, repeat: int, warmup: int) -> dict[str, float | int]:
    for _ in range(warmup):
        operation()
    samples: list[float] = []
    for _ in range(repeat):
        started = time.perf_counter()
        operation()
        samples.append((time.perf_counter() - started) * 1000)
    ordered = sorted(samples)
    return {
        "runs": repeat,
        "min_ms": round(min(samples), 3),
        "median_ms": round(statistics.median(samples), 3),
        "p90_ms": round(ordered[int(0.9 * (len(ordered) - 1))], 3),
    }


def run(repeat: int = 7, warmup: int = 2) -> dict[str, object]:
    results: dict[str, object] = {}
    with tempfile.TemporaryDirectory(prefix="pytexmk-bench-") as raw:
        root = Path(raw)
        _build_project(root)
        log_path = _build_log(root)
        previous = Path.cwd()
        os.chdir(root)
        try:
            tex_count = sum(1 for _ in iter_tex_sources("main"))
            source_count = sum(1 for _ in iter_source_files("main"))
            results["iter_tex_sources"] = {
                "files": tex_count,
                **_measure(
                    lambda: sum(1 for _ in iter_tex_sources("main")),
                    repeat=repeat,
                    warmup=warmup,
                ),
            }
            results["iter_source_files"] = {
                "files": source_count,
                **_measure(
                    lambda: sum(1 for _ in iter_source_files("main")),
                    repeat=repeat,
                    warmup=warmup,
                ),
            }
            results["tail_file"] = {
                "bytes": log_path.stat().st_size,
                **_measure(
                    lambda: tail_file(log_path),
                    repeat=repeat,
                    warmup=warmup,
                ),
            }
        finally:
            os.chdir(previous)
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "repeat": repeat,
        "warmup": warmup,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.repeat < 1 or args.warmup < 0:
        parser.error("--repeat 必须 >= 1，--warmup 必须 >= 0")
    payload = run(repeat=args.repeat, warmup=args.warmup)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
