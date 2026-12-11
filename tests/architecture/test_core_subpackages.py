"""core 域子包的依赖纪律：单向、无环、跨子包只走公开符号。

方案 A 的边界不是「任意子目录」，而是有方向的域图：
``shared → project/reporting/tools → detection → engine → delivery → submission``
（左侧可被右侧依赖，反向不允许）。这里只做静态 import 图校验，不做运行期探测。
core 根目录只允许 ``__init__.py``，域门面与子模块都参与域判定。
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "pytexmk"
CORE_ROOT = PACKAGE_ROOT / "core"

#: 允许的域依赖方向：数值小的域可被数值大的域依赖，同域内部不受限。
DOMAIN_RANK = {
    "shared": 0,
    "project": 1,
    "reporting": 1,
    "tools": 1,
    "detection": 2,
    "engine": 3,
    "delivery": 4,
    "submission": 5,
}


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(PACKAGE_ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _module_paths() -> dict[str, Path]:
    return {_module_name(p): p for p in CORE_ROOT.rglob("*.py")}


def _resolve_import(path: Path, node: ast.ImportFrom) -> str:
    package = list(path.relative_to(PACKAGE_ROOT).with_suffix("").parts)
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


def _iter_imports():
    """产出 (源模块, 目标模块, 导入名列表, 相对文件)。"""
    for path in sorted(CORE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        relative = path.relative_to(PACKAGE_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target = _resolve_import(path, node)
                if target == "core":
                    # ``from .. import engine`` / ``from pytexmk.core import delivery``
                    # 导入的是域包本身，按包边记账；不把它当成包内符号去查 __all__。
                    for name in (a.name for a in node.names):
                        if name in DOMAIN_RANK:
                            yield _module_name(path), f"core.{name}", [], relative
                    continue
                if target:
                    yield _module_name(path), target, [a.name for a in node.names], relative
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name
                    if name.startswith("pytexmk."):
                        name = name[len("pytexmk.") :]
                    yield _module_name(path), name, [name.rsplit(".", 1)[-1]], relative


def _domain(module: str) -> str | None:
    parts = module.split(".")
    if len(parts) < 2 or parts[0] != "core":
        return None
    return parts[1] if parts[1] in DOMAIN_RANK else None


def _domain_edges() -> list[tuple[str, str, str]]:
    """只保留域到域、且跨域的边：(源域, 目标域, 证据)。"""
    edges = []
    for source, target, _names, relative in _iter_imports():
        src, dst = _domain(source), _domain(target)
        if src and dst and src != dst:
            edges.append((src, dst, f"{relative}: {source} → {target}"))
    return edges


def test_core_root_is_thin():
    """core 根目录只允许门面 ``__init__.py``，禁止再长出平铺实现模块。"""
    unexpected = sorted(p.name for p in CORE_ROOT.glob("*.py") if p.name != "__init__.py")
    assert not unexpected, "core 根目录出现平铺模块：" + ", ".join(unexpected)


def test_core_domain_dependencies_point_downward():
    """域依赖只能指向更底层；出现反向边即说明职责被接反了。"""
    violations = [
        evidence
        for src, dst, evidence in _domain_edges()
        if DOMAIN_RANK[src] < DOMAIN_RANK[dst]
    ]
    assert not violations, "core 域出现向上依赖：\n" + "\n".join(violations)


def test_core_domain_graph_is_acyclic():
    """即使方向表放行，也不允许域之间形成运行期 import 环。"""
    graph: dict[str, set[str]] = {name: set() for name in DOMAIN_RANK}
    for src, dst, _evidence in _domain_edges():
        graph[src].add(dst)

    state: dict[str, int] = {}

    def visit(node: str, stack: list[str]) -> None:
        state[node] = 1
        stack.append(node)
        for child in sorted(graph[node]):
            if state.get(child) == 1:
                cycle = stack[stack.index(child) :] + [child]
                raise AssertionError("core 域 import 环：" + " → ".join(cycle))
            if not state.get(child):
                visit(child, stack)
        stack.pop()
        state[node] = 2

    for node in sorted(graph):
        if not state.get(node):
            visit(node, [])


def _all_names(path: Path) -> set[str] | None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "__all__"
            for target in node.targets
        ):
            return set(ast.literal_eval(node.value))
    return None


def test_cross_domain_imports_use_public_symbols():
    """跨域只走公开名：不引私有名、不穿私有模块；有 ``__all__`` 就按它校验。"""
    modules = _module_paths()
    violations: list[str] = []
    for source, target, names, relative in _iter_imports():
        src, dst = _domain(source), _domain(target)
        if not src or not dst or src == dst:
            continue
        if any(part.startswith("_") for part in target.split(".")):
            violations.append(f"{relative}: 跨域导入私有模块 {target}")
            continue
        private = [name for name in names if name.startswith("_") and not name.startswith("__")]
        if private:
            violations.append(f"{relative}: 跨域导入私有名 {', '.join(private)}")
        target_path = modules.get(target)
        exported = _all_names(target_path) if target_path else None
        if exported is not None:
            missing = [name for name in names if name not in exported and not name.startswith("__")]
            if missing:
                violations.append(
                    f"{relative}: {target} 未在 __all__ 导出 {', '.join(missing)}"
                )
    assert not violations, "core 跨域导入越过门面：\n" + "\n".join(violations)
