"""主编译域的公开入口。

``run`` 是唯一编译入口；收敛循环、命令组装与子进程执行都在同包子模块里。
跨域只经这里导出的公开名调用，不直连子模块内部。
"""

from .engine import (
    ACTIONABLE_DIMS,
    DEFAULT_MAX_EXTRA_COMPILATIONS,
    BuildOutcome,
    CompilationLoop,
    build_key,
    build_options,
    run,
)

__all__ = [
    "ACTIONABLE_DIMS",
    "BuildOutcome",
    "CompilationLoop",
    "DEFAULT_MAX_EXTRA_COMPILATIONS",
    "build_key",
    "build_options",
    "run",
]
