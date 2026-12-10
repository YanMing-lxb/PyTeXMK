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


def test_core_has_no_cli_argparse_rich_or_sys_exit():
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.glob("core/**/*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".", 1)[0]
                if root in {"argparse", "rich"}:
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno} 导入 {root}")
                if root == "pytexmk" and node.module:
                    parts = node.module.split(".")
                    if len(parts) > 1 and parts[1] == "cli":
                        violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno} 导入 CLI")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".", 1)[0] in {"argparse", "rich"}:
                        violations.append(
                            f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno} 导入 {alias.name}"
                        )
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "sys"
                and node.func.attr == "exit"
            ):
                violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno} 调用 sys.exit")
    assert not violations, "core 层越过边界：\n" + "\n".join(violations)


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
