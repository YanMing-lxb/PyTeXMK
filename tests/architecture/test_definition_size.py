"""定义尺寸闸：类 ≤400 行 / 方法数 ≤25，函数 ≤120 行。

历史超限定义写入 allowlist，只允许继续下降；新增定义不得再突破阈值。
"""

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "pytexmk"

MAX_CLASS_LINES = 400
MAX_CLASS_METHODS = 25
MAX_FUNCTION_LINES = 120

#: 重构前已存在、尚未拆到阈值内的定义；记录当前上限，只减不增。
FUNCTION_ALLOWLIST = {
    "core/engine.py:_run_impl": 233,
    "core/submission/pack.py:build_pack_em": 238,
    "core/submission/pack.py:build_pack": 193,
    "cli/cli_args.py:build_parser": 201,
    "cli/pack.py:run_submission_pack": 189,
}


def _qualified_name(stack: list[str], name: str) -> str:
    return ".".join([*stack, name])


def _walk_defs(path: Path, tree: ast.AST):
    rel = path.relative_to(PACKAGE_ROOT).as_posix()

    def walk(node: ast.AST, stack: list[str]):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                yield "class", rel, _qualified_name(stack, child.name), child
                yield from walk(child, [*stack, child.name])
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield "function", rel, _qualified_name(stack, child.name), child
                yield from walk(child, [*stack, child.name])
            else:
                yield from walk(child, stack)

    yield from walk(tree, [])


def test_definition_size():
    class_violations: list[str] = []
    function_violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for kind, rel, name, node in _walk_defs(path, tree):
            lines = node.end_lineno - node.lineno + 1
            if kind == "class":
                methods = sum(
                    isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    for item in node.body
                )
                if lines > MAX_CLASS_LINES or methods > MAX_CLASS_METHODS:
                    class_violations.append(
                        f"{rel}:{name} 行数 {lines} / 方法 {methods}"
                    )
                continue
            key = f"{rel}:{name}"
            budget = FUNCTION_ALLOWLIST.get(key, MAX_FUNCTION_LINES)
            if lines > budget:
                function_violations.append(f"{key} 行数 {lines} > {budget}")

    assert not class_violations, "类尺寸超限：\n" + "\n".join(class_violations)
    assert not function_violations, "函数尺寸超限：\n" + "\n".join(function_violations)
