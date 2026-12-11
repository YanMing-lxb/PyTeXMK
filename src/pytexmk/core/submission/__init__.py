"""投稿包子系统：对外只暴露本包，内部按 model → collect → compat → verify → em → pack 单向依赖。"""

from .collect import MissingFlsError
from .compat import PDFLATEX_INCOMPATIBLE, sanitize_preamble, scan_compat
from .em import EmPackError
from .model import CompatReport, EmEntry, EmValidation, PackResult
from .pack import (
    SUBMISSION_NOTES_TXT,
    build_pack,
    build_pack_em,
    count_submission_files,
)
from .verify_log import validation_warning_items

#: 对外出口：只保留公开 API；测试需要内部构造时直接 import 对应子模块。
__all__ = [
    "CompatReport",
    "EmEntry",
    "EmValidation",
    "EmPackError",
    "MissingFlsError",
    "PackResult",
    "PDFLATEX_INCOMPATIBLE",
    "SUBMISSION_NOTES_TXT",
    "build_pack",
    "build_pack_em",
    "count_submission_files",
    "scan_compat",
    "sanitize_preamble",
    "validation_warning_items",
]
