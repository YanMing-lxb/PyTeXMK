"""核对文档中的测试/源码统计数字，防止 CHANGELOG 与索引悄悄过期。

只检查“当前基线”类数字：测试文件数、收集用例数、按层文件数、源码模块数。
历史 CHANGELOG 条目里的旧数字不参与比较。默认只做 pytest 收集（不执行），
``--run`` 时额外执行全量用例并核对 passed/skipped。

退出码：0 全部一致；1 有差异；2 文档格式缺失。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
TESTS = REPO_ROOT / "tests"
SRC = REPO_ROOT / "src" / "pytexmk"
LAYERS = ("unit", "cli", "integration", "regressions", "contract", "architecture")


class Mismatch:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, where: str, expected: str, actual: str) -> None:
        self.items.append(f"{where}: 文档={expected} 实际={actual}")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _first(pattern: str, text: str) -> tuple[int, ...] | None:
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        return None
    return tuple(int(group) for group in match.groups())


def _test_files() -> dict[str, int]:
    counts: dict[str, int] = {}
    for layer in LAYERS:
        counts[layer] = sum(
            1
            for path in (TESTS / layer).glob("*.py")
            if path.name != "conftest.py"
        )
    counts["total"] = sum(counts.values())
    return counts


def _collected() -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    match = re.search(r"(\d+) tests? collected", proc.stdout + proc.stderr)
    if match is None:
        raise RuntimeError("pytest --collect-only 未输出收集数量")
    return int(match.group(1))


def _executed() -> tuple[int, int]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    text = proc.stdout + proc.stderr
    passed = re.search(r"(\d+) passed", text)
    skipped = re.search(r"(\d+) skipped", text)
    if passed is None:
        raise RuntimeError("pytest 未输出 passed 数量")
    return int(passed.group(1)), int(skipped.group(1)) if skipped else 0


def _check_guide(mismatch: Mismatch, files: dict[str, int], collected: int) -> None:
    path = DOCS / "测试索引与修改指南.md"
    text = _read(path)
    top = _first(r"当前：(\d+) 个文件、(\d+) 条用例", text)
    if top is None:
        mismatch.add(str(path.relative_to(REPO_ROOT)), "缺少“当前：N 个文件、M 条用例”", "未找到")
    else:
        if top[0] != files["total"]:
            mismatch.add(f"{path.name} 总文件数", str(top[0]), str(files["total"]))
        if top[1] != collected:
            mismatch.add(f"{path.name} 总用例数", str(top[1]), str(collected))
    for layer in LAYERS:
        # 每个层标题在文件中唯一：按层中文名定位，避免误读其他括号
        section = {
            "unit": "单元层",
            "cli": "CLI 层",
            "integration": "集成层",
            "regressions": "回归层",
            "contract": "契约层",
            "architecture": "架构层",
        }[layer]
        match = re.search(rf"### {section}（(\d+) 个", text)
        if match is None:
            mismatch.add(f"{path.name} {section}", "缺少文件数标题", "未找到")
        elif int(match.group(1)) != files[layer]:
            mismatch.add(
                f"{path.name} {section}", match.group(1), str(files[layer])
            )


def _check_readme(mismatch: Mismatch, files: dict[str, int], collected: int) -> None:
    path = TESTS / "README.md"
    text = _read(path)
    top = _first(r"当前共 (\d+) 个文件、(\d+) 条用例", text)
    if top is None:
        mismatch.add(str(path.relative_to(REPO_ROOT)), "缺少“当前共 N 个文件、M 条用例”", "未找到")
    else:
        if top[0] != files["total"]:
            mismatch.add(f"{path.name} 总文件数", str(top[0]), str(files["total"]))
        if top[1] != collected:
            mismatch.add(f"{path.name} 总用例数", str(top[1]), str(collected))
    for layer in LAYERS:
        match = re.search(rf"\|\s*`{layer}/`\s*\|\s*(\d+)\s*\|", text)
        if match is None:
            mismatch.add(f"{path.name} {layer}/", "缺少目录表行", "未找到")
        elif int(match.group(1)) != files[layer]:
            mismatch.add(f"{path.name} {layer}/", match.group(1), str(files[layer]))


def _check_architecture(mismatch: Mismatch) -> None:
    path = DOCS / "architecture.md"
    text = _read(path)
    match = re.search(r"共 \*\*(\d+)\*\* 个 Python 文件", text)
    actual = sum(1 for _ in SRC.rglob("*.py"))
    if match is None:
        mismatch.add(path.name, "缺少“共 **N** 个 Python 文件”", "未找到")
    elif int(match.group(1)) != actual:
        mismatch.add(f"{path.name} 源码文件数", match.group(1), str(actual))


def check(run: bool = False) -> list[str]:
    mismatch = Mismatch()
    files = _test_files()
    collected = _collected()
    _check_guide(mismatch, files, collected)
    _check_readme(mismatch, files, collected)
    _check_architecture(mismatch)
    if run:
        passed, skipped = _executed()
        guide = _read(DOCS / "测试索引与修改指南.md")
        readme = _read(TESTS / "README.md")
        for label, text in (("guide", guide), ("README", readme)):
            if label == "guide":
                # 索引顶部先写“忽略契约层”的子集，通过/跳过基线在运行命令注释里。
                match = re.search(
                    r"全量 \d+ 条（(\d+) passed / (\d+) skipped", text
                )
            else:
                match = re.search(r"(\d+) passed / (\d+) skipped", text)
            if match is None:
                mismatch.add(label, "缺少 passed/skipped 基线", "未找到")
            elif (int(match.group(1)), int(match.group(2))) != (passed, skipped):
                mismatch.add(
                    f"{label} passed/skipped",
                    f"{match.group(1)}/{match.group(2)}",
                    f"{passed}/{skipped}",
                )
    return mismatch.items


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="额外执行全量 pytest")
    args = parser.parse_args(argv)
    try:
        problems = check(run=args.run)
    except RuntimeError as exc:
        print(f"检查失败: {exc}")
        return 2
    if problems:
        print("文档统计与当前仓库不一致:")
        for item in problems:
            print(f"- {item}")
        return 1
    print("文档统计与当前仓库一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
