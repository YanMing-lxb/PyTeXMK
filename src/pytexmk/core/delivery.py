"""编译产物交付的公开入口。

实现按归档、复用判定、路径命名拆到同层子模块；本模块只保留稳定导入面。
"""

from .delivery_archive import (
    ArchiveResult,
    archive,
    capture,
    discard_stale_synctex,
    publish,
    record_output_digests,
    same_bytes,
    sweep_stale_root_aux,
    validate,
)
from .delivery_naming import (
    INDEX_ARTIFACT_SUFFIXES,
    named_index_aux,
    same_directory,
)
from .delivery_reuse import (
    SkipDecision,
    can_skip,
    current_build_key,
    diagnostics_reusable,
    outputs_match_record,
    outputs_present,
)

__all__ = [
    "ArchiveResult",
    "INDEX_ARTIFACT_SUFFIXES",
    "SkipDecision",
    "archive",
    "can_skip",
    "capture",
    "current_build_key",
    "diagnostics_reusable",
    "discard_stale_synctex",
    "named_index_aux",
    "outputs_match_record",
    "outputs_present",
    "publish",
    "record_output_digests",
    "same_bytes",
    "same_directory",
    "sweep_stale_root_aux",
    "validate",
]
