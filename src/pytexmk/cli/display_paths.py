"""CLI 路径显示：统一按项目根相对展示，失败时退回原路径。"""

from pathlib import Path


def display_relative(path: Path, root: Path) -> str:
    """返回相对 ``root`` 的 POSIX 路径；路径不在项目内或无法解析时原样返回。"""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path)
