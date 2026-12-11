"""编译状态检测子包。

检测器实现按缓存/快照/文献/索引/日志拆在同包 mixin 里；这里是对外唯一公开入口。
"""

from ..shared.signals import (
    PERMANENT_PATTERN_TOKENS,
    RERUN_LOG_PATTERNS,
    BibEngine,
    DetectionResult,
    LogFacts,
)
from .facade import CompilationDetector

__all__ = [
    "BibEngine",
    "CompilationDetector",
    "DetectionResult",
    "LogFacts",
    "PERMANENT_PATTERN_TOKENS",
    "RERUN_LOG_PATTERNS",
]
