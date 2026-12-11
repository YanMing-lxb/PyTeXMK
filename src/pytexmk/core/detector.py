"""PyTeXMK

模块职责边界（五层架构 core 层）：编译状态检测的公开入口。

检测实现已按缓存/文献/索引/日志拆到 ``core.detection`` 子包；本模块只保留
稳定导入路径，供 runner、engine 与测试继续使用。
"""

from .detection import CompilationDetector
from .signals import (
    PERMANENT_PATTERN_TOKENS,
    RERUN_LOG_PATTERNS,
    BibEngine,
    DetectionResult,
    LogFacts,
)

__all__ = [
    "BibEngine",
    "CompilationDetector",
    "DetectionResult",
    "LogFacts",
    "PERMANENT_PATTERN_TOKENS",
    "RERUN_LOG_PATTERNS",
]
