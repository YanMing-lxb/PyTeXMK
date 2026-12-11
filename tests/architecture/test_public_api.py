"""公开 API 纪律：``__all__`` 只能导出真实存在且非私有的名字。"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "pytexmk"


def _module_files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def _all_names(tree: ast.Module) -> list[str]:
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets):
            continue
        value = ast.literal_eval(node.value)
        assert isinstance(value, list) and all(isinstance(name, str) for name in value)
        return value
    return []


def _top_level_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(
                target.id for target in node.targets if isinstance(target, ast.Name)
            )
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names if alias.name != "*")
    return names


def test_all_exports_exist_and_are_public():
    violations: list[str] = []
    for path in _module_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        exported = _all_names(tree)
        if not exported:
            continue
        defined = _top_level_names(tree)
        relative = path.relative_to(SRC).as_posix()
        for name in exported:
            if name.startswith("_"):
                violations.append(f"{relative}: __all__ 导出私有名 {name}")
            if name not in defined:
                violations.append(f"{relative}: __all__ 导出未定义名 {name}")
    assert not violations, "\n".join(violations)


def test_no_private_names_in_all_exports():
    violations: list[str] = []
    for path in _module_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        relative = path.relative_to(SRC).as_posix()
        violations.extend(
            f"{relative}: {name}" for name in _all_names(tree) if name.startswith("_")
        )
    assert not violations, "\n".join(violations)
