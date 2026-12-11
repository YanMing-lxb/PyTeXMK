"""输出软目标报告：模块/类/函数尺寸与 C901 告警，不阻塞 CI。

硬闸由 ``ruff``（C901 ≤ 15）与 ``tests/architecture``（750/400/120 行）负责；
本脚本只把 500/300/80 与 C901 12 的存量债务列给评审，退出码恒为 0。
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_MODULE_LINES = 500
MAX_CLASS_LINES = 300
MAX_CLASS_METHODS = 20
MAX_FUNCTION_LINES = 80
SOFT_COMPLEXITY = 12


@dataclass(frozen=True)
class Definition:
    path: str
    qualname: str
    lines: int
    methods: int = 0


class _DefinitionVisitor(ast.NodeVisitor):
    def __init__(self, relative: str) -> None:
        self.relative = relative
        self.stack: list[str] = []
        self.functions: list[Definition] = []
        self.classes: list[Definition] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        name = ".".join([*self.stack, node.name])
        methods = sum(
            isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            for child in node.body
        )
        self.classes.append(
            Definition(
                self.relative,
                name,
                node.end_lineno - node.lineno + 1,
                methods,
            )
        )
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._record_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._record_function(node)

    def _record_function(
        self, node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> None:
        name = ".".join([*self.stack, node.name])
        self.functions.append(
            Definition(
                self.relative,
                name,
                node.end_lineno - node.lineno + 1,
            )
        )
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()


def _scan(root: Path) -> tuple[int, list[Definition], list[Definition], list[Definition]]:
    module_count = 0
    large_modules: list[Definition] = []
    classes: list[Definition] = []
    functions: list[Definition] = []
    for path in sorted(root.rglob("*.py")):
        module_count += 1
        relative = path.relative_to(root).as_posix()
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines > MAX_MODULE_LINES:
            large_modules.append(Definition(relative, relative, lines))
        visitor = _DefinitionVisitor(relative)
        visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
        classes.extend(visitor.classes)
        functions.extend(visitor.functions)
    return module_count, large_modules, classes, functions


def _ruff_complexity(root: Path) -> tuple[list[dict[str, object]], str | None]:
    executable = Path(sys.executable).with_name(
        "ruff.exe" if os.name == "nt" else "ruff"
    )
    command = str(executable) if executable.exists() else shutil.which("ruff")
    if not command:
        return [], "未找到 ruff，跳过 C901 报告"
    result = subprocess.run(
        [
            command,
            "check",
            "--select",
            "C901",
            "--config",
            f"lint.mccabe.max-complexity={SOFT_COMPLEXITY}",
            "--output-format",
            "json",
            "src/pytexmk",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode not in {0, 1} or not result.stdout.strip():
        return [], f"ruff C901 报告失败（退出码 {result.returncode}）：{result.stderr.strip()}"
    try:
        items = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return [], f"ruff C901 输出不是 JSON：{exc}"
    return [
        item
        for item in items
        if item.get("code") == "C901"
    ], None


def _print_definitions(title: str, items: list[Definition]) -> None:
    print(f"\n{title}（{len(items)}）")
    if not items:
        print("  （无）")
        return
    for item in sorted(items, key=lambda value: value.lines, reverse=True):
        extra = f" / {item.methods} 方法" if item.methods else ""
        print(f"  {item.lines:4d} 行{extra}  {item.path}:{item.qualname}")


def _display_path(root: Path, filename: str) -> str:
    try:
        return Path(filename).resolve().relative_to(root).as_posix()
    except ValueError:
        return filename


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    package = root / "src" / "pytexmk"
    module_count, large_modules, classes, functions = _scan(package)
    print("PyTeXMK 软目标报告（非阻塞；硬闸见 ruff C901 15 与 tests/architecture）")
    print(f"范围：{package.relative_to(root).as_posix()}，共 {module_count} 个模块")
    _print_definitions(f"模块 > {MAX_MODULE_LINES} 行", large_modules)
    _print_definitions(
        f"类 > {MAX_CLASS_LINES} 行或 > {MAX_CLASS_METHODS} 个直接方法",
        [
            item
            for item in classes
            if item.lines > MAX_CLASS_LINES or item.methods > MAX_CLASS_METHODS
        ],
    )
    _print_definitions(
        f"函数 > {MAX_FUNCTION_LINES} 行",
        [item for item in functions if item.lines > MAX_FUNCTION_LINES],
    )

    complexity, error = _ruff_complexity(root)
    print(f"\nC901 > {SOFT_COMPLEXITY}（{len(complexity)}）")
    if error:
        print(f"  {error}")
    elif not complexity:
        print("  （无）")
    else:
        for item in sorted(
            complexity,
            key=lambda value: value["message"],
            reverse=True,
        ):
            location = item["location"]
            print(
                f"  {_display_path(root, str(item['filename']))}:{location['row']}"
                f"  {item['message']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
