"""结构化子项目发现与写回的公开入口。

扫描、标签分配在 :mod:`pytexmk.core.project.subproject_scan`；条目合并与
``[subprojects]`` 写回在 :mod:`pytexmk.core.project.subproject_merge`。
"""

from .subproject_merge import merge_entries, write_subprojects_to_rc
from .subproject_scan import (
    SubprojectEntry,
    discover_subprojects,
    has_magic,
    scan_settings,
)

__all__ = [
    "SubprojectEntry",
    "discover_subprojects",
    "has_magic",
    "merge_entries",
    "scan_settings",
    "write_subprojects_to_rc",
]
