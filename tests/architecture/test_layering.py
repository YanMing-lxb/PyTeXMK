"""五层依赖纪律的机械校验。

目标结构：``cli → core → config → io → base``。这里只看**静态 import 图**，
不做运行期探测；任何一条失败都说明重构把某条边接反了。
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "pytexmk"
LAYER_RANK = {"base": 0, "io": 1, "config": 2, "core": 3, "cli": 4}
CORE_PACKAGES = {"core"}


def _relative_parts(path: Path) -> tuple[str, ...]:
    return path.relative_to(PACKAGE_ROOT).with_suffix("").parts


def _module_layer(path: Path) -> str | None:
    parts = _relative_parts(path)
    if len(parts) < 2:
        return None  # 根包 __init__ / __main__ 是公共壳，不参与分层
    return parts[0] if parts[0] in LAYER_RANK else None


def _resolve_import(path: Path, node: ast.ImportFrom) -> str:
    """把 ``from ..core.x import y`` / ``from pytexmk.core.x import y`` 还原成 ``core.x``。"""
    package = list(_relative_parts(path))
    if package[-1] == "__init__":
        package = package[:-1]
    else:
        package = package[:-1]
    if node.level:
        package = package[: len(package) - (node.level - 1)]
        if node.module:
            package.extend(node.module.split("."))
        return ".".join(package)
    module = node.module or ""
    if module == "pytexmk":
        return ""
    if module.startswith("pytexmk."):
        return module[len("pytexmk.") :]
    return module


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            yield _resolve_import(path, node), [a.name for a in node.names]
        elif isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name.startswith("pytexmk."):
                    name = name[len("pytexmk.") :]
                yield name, [name.rsplit(".", 1)[-1]]


def test_imports_only_point_downward():
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        src = _module_layer(path)
        if src is None:
            continue
        for target, _names in _imports(path):
            dst = target.split(".", 1)[0]
            if dst in LAYER_RANK and LAYER_RANK[src] < LAYER_RANK[dst]:
                violations.append(
                    f"{path.relative_to(PACKAGE_ROOT)}: {src} → {dst}"
                )
    assert not violations, "出现向上依赖：\n" + "\n".join(violations)


def _core_import_violations(path: Path, node: ast.AST) -> list[str]:
    """单个 import 节点越过 core 边界的证据。"""
    relative = path.relative_to(PACKAGE_ROOT)
    if isinstance(node, ast.ImportFrom):
        root = (node.module or "").split(".", 1)[0]
        violations = []
        if root in {"argparse", "rich"}:
            violations.append(f"{relative}:{node.lineno} 导入 {root}")
        if root == "pytexmk" and node.module:
            parts = node.module.split(".")
            if len(parts) > 1 and parts[1] == "cli":
                violations.append(f"{relative}:{node.lineno} 导入 CLI")
        if any(alias.name == "exit_pytexmk" for alias in node.names):
            violations.append(f"{relative}:{node.lineno} 导入 exit_pytexmk")
        return violations
    if isinstance(node, ast.Import):
        return [
            f"{relative}:{node.lineno} 导入 {alias.name}"
            for alias in node.names
            if alias.name.split(".", 1)[0] in {"argparse", "rich"}
        ]
    return []


def _core_call_violations(path: Path, node: ast.AST) -> list[str]:
    """单个调用节点越过 core 边界的证据。"""
    if not isinstance(node, ast.Call):
        return []
    relative = path.relative_to(PACKAGE_ROOT)
    func = node.func
    if isinstance(func, ast.Name) and func.id == "exit_pytexmk":
        return [f"{relative}:{node.lineno} 调用 exit_pytexmk"]
    if not (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
    ):
        return []
    if func.value.id == "sys" and func.attr == "exit":
        return [f"{relative}:{node.lineno} 调用 sys.exit"]
    if func.value.id == "os" and func.attr == "_exit":
        return [f"{relative}:{node.lineno} 调用 os._exit"]
    return []


def _core_boundary_violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    violations: list[str] = []
    for node in ast.walk(tree):
        violations.extend(_core_import_violations(path, node))
        violations.extend(_core_call_violations(path, node))
    return violations


def test_core_has_no_cli_argparse_rich_or_sys_exit():
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.glob("core/**/*.py")):
        violations.extend(_core_boundary_violations(path))
    assert not violations, "core 层越过边界：\n" + "\n".join(violations)


def test_core_and_io_do_not_import_terminal_ui():
    """core/io 只依赖无 UI 的基座；终端实现由 CLI 适配。"""
    violations: list[str] = []
    for layer in ("core", "io"):
        for path in sorted((PACKAGE_ROOT / layer).glob("**/*.py")):
            relative = path.relative_to(PACKAGE_ROOT)
            for target, _names in _imports(path):
                if target in {"base.console", "base.messages"} or target == "rich":
                    violations.append(f"{relative} 导入 {target}")
    assert not violations, "core/io 仍直接依赖终端：\n" + "\n".join(violations)


def test_core_and_io_do_not_print_to_terminal():
    """core/io 不得直接写终端：输出统一经 OutputPort，由 CLI 渲染。"""
    violations: list[str] = []
    for layer in ("core", "io"):
        for path in sorted((PACKAGE_ROOT / layer).glob("**/*.py")):
            relative = path.relative_to(PACKAGE_ROOT)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "print"
                ):
                    violations.append(f"{relative}:{node.lineno} 调用 print")
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "sys"
                    and node.attr == "stderr"
                ):
                    violations.append(f"{relative}:{node.lineno} 访问 sys.stderr")
    assert not violations, "core/io 仍直接写终端：\n" + "\n".join(violations)


def test_core_and_io_do_not_transitively_reach_terminal_ui():
    """core/io 不得经 base.exit 等中间模块**传递**到达 Rich / 终端实现。

    直接 import 检查只能证明“没有直接写 rich”，不能证明 core 可在无终端环境
    复用；这里沿运行期 import 图（含函数内 import）做闭包检查。
    """
    modules = _module_paths()
    ui_targets = {"base.console", "base.messages", "rich"}
    graph: dict[str, set[str]] = {name: set() for name in modules}
    for name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in _runtime_nodes(tree):
            targets: list[str] = []
            if isinstance(node, ast.ImportFrom):
                target = _resolve_import(path, node)
                targets = [target] if target else []
            elif isinstance(node, ast.Import):
                targets = [
                    alias.name[len("pytexmk.") :]
                    if alias.name.startswith("pytexmk.")
                    else alias.name
                    for alias in node.names
                ]
            for target in targets:
                if target in modules or target in ui_targets:
                    graph[name].add(target)

    graph.setdefault("rich", set())
    violations: list[str] = []
    for layer in ("core", "io"):
        for start in sorted(name for name in modules if name.split(".", 1)[0] == layer):
            queue = [(start, [start])]
            seen = {start}
            found: list[str] | None = None
            while queue:
                current, path = queue.pop(0)
                if current in ui_targets:
                    found = path
                    break
                for nxt in sorted(graph.get(current, ())):
                    if nxt not in seen:
                        seen.add(nxt)
                        queue.append((nxt, path + [nxt]))
            if found:
                violations.append(" → ".join(found))
    assert not violations, "core/io 仍传递依赖终端：\n" + "\n".join(violations)



def test_no_private_imports_across_layer_packages():
    """跨层只走公开符号；同一层/同一子包内部允许私有协作。"""
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        src = _module_layer(path)
        if src is None:
            continue
        for target, names in _imports(path):
            dst = target.split(".", 1)[0]
            if dst not in LAYER_RANK or dst == src:
                continue
            for name in names:
                if name.startswith("_") and not name.startswith("__"):
                    violations.append(
                        f"{path.relative_to(PACKAGE_ROOT)}: {src} → {dst} 引私有 {name}"
                    )
    assert not violations, "跨层私有导入：\n" + "\n".join(violations)


def test_no_private_imports_within_same_layer():
    """同层协作也走公开名；私有名只在模块内部使用。"""
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        src = _module_layer(path)
        if src is None:
            continue
        for target, names in _imports(path):
            dst = target.split(".", 1)[0]
            if dst != src:
                continue
            for name in names:
                if name.startswith("_") and not name.startswith("__"):
                    violations.append(
                        f"{path.relative_to(PACKAGE_ROOT)}: {src} 引私有 {name}"
                    )
    assert not violations, "同层私有导入：\n" + "\n".join(violations)


def _module_name(path: Path) -> str:
    parts = list(_relative_parts(path))
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _module_paths() -> dict[str, Path]:
    return {_module_name(p): p for p in PACKAGE_ROOT.rglob("*.py")}


def _runtime_nodes(node: ast.AST):
    """遍历运行期 AST，跳过 ``if TYPE_CHECKING:`` 的类型专用分支。"""
    for child in ast.iter_child_nodes(node):
        if (
            isinstance(child, ast.If)
            and isinstance(child.test, ast.Name)
            and child.test.id == "TYPE_CHECKING"
        ):
            continue
        yield child
        yield from _runtime_nodes(child)


def _runtime_targets(path: Path, node: ast.AST) -> list[str]:
    if isinstance(node, ast.ImportFrom):
        target = _resolve_import(path, node)
        return [target] if target else []
    if isinstance(node, ast.Import):
        return [
            alias.name[len("pytexmk.") :]
            for alias in node.names
            if alias.name.startswith("pytexmk.")
        ]
    return []


def test_no_runtime_import_cycles():
    """同层/跨层都不允许运行期 import 环；TYPE_CHECKING 边单独处理。"""
    modules = _module_paths()
    graph: dict[str, set[str]] = {name: set() for name in modules}
    for name, path in modules.items():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in _runtime_nodes(tree):
            for target in _runtime_targets(path, node):
                if target in modules and target != name:
                    graph[name].add(target)

    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for child in sorted(graph[node]):
            if state.get(child) == 1:
                cycle = stack[stack.index(child) :] + [child]
                raise AssertionError("运行期 import 环：" + " → ".join(cycle))
            if not state.get(child):
                visit(child)
        stack.pop()
        state[node] = 2

    for name in sorted(graph):
        if not state.get(name):
            visit(name)


def test_root_package_stays_a_thin_shell():
    """根包只做入口转发；模块级不得直接 import 五层包。"""
    violations: list[str] = []
    for path in (PACKAGE_ROOT / "__init__.py", PACKAGE_ROOT / "__main__.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                target = _resolve_import(path, node)
            elif isinstance(node, ast.Import):
                target = node.names[0].name if node.names else ""
                if target.startswith("pytexmk."):
                    target = target[len("pytexmk.") :]
            else:
                continue
            if target and target.split(".", 1)[0] in LAYER_RANK:
                violations.append(
                    f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno} 模块级 import {target}"
                )
    assert not violations, "根包不应直接依赖分层模块：\n" + "\n".join(violations)


def test_workflow_state_is_composed_by_responsibility():
    """WorkflowState 只保留六个组合字段，旧平铺字段与 __getattr__ 都不得复活。"""
    from dataclasses import fields

    from pytexmk.cli.state import WorkflowState

    assert [f.name for f in fields(WorkflowState)] == [
        "context",
        "project",
        "build",
        "submission",
        "stats",
        "tools",
    ]
    assert "__getattr__" not in WorkflowState.__dict__
    old_fields = {
        "args",
        "logger",
        "config_dict",
        "work_root",
        "root_cwd",
        "default_file",
        "explicit_default",
        "compiled_program",
        "non_quiet",
        "outdir",
        "auxdir",
        "project_name",
        "output_name",
        "out_files",
        "aux_files",
        "aux_regex_files",
        "index_options",
        "main_files_in_root",
        "all_magic_comments",
        "magic_comments",
        "native_build",
        "shell_escape",
        "synctex",
        "interaction",
        "extra_args",
        "max_extra_compilations",
        "preflight_enabled",
        "preflight_depth",
        "submission_reproducible",
        "submission_output_dir",
        "submission_keep_preamble",
        "submission_preset",
        "start_time",
        "start_perf",
        "runtime_dict",
        "preview_after_compile",
        "last_summary",
        "warning_block",
        "round_callback",
        "mfo",
        "mro",
        "pfo",
    }
    assert not old_fields & {f.name for f in fields(WorkflowState)}
