"""投稿包子系统：对外只暴露本包，内部按 model → collect → compat → verify → em → pack 单向依赖。"""

from .collect import (
    MissingFlsError,
    _engine_mismatch_warning,
    _fls_files,
    _infer_engine_from_log,
    _pdf_summary,
    _pdf_summary_cache,
    _require_fls,
)
from .compat import PDFLATEX_INCOMPATIBLE, sanitize_preamble, scan_compat
from .em import EmPackError, _em_flatten, _graphics_prefixes, _invalid_flat_name
from .model import CompatReport, EmEntry, EmValidation, PackResult
from .pack import (
    SUBMISSION_NOTES_TXT,
    _SubmissionStager,
    _write_zip,
    build_pack,
    build_pack_em,
    count_submission_files,
)
from .verify import _default_em_validator, validation_warning_items

#: 对外出口：公开 API + 测试仍直接引用的内部符号。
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
    "_SubmissionStager",
    "_write_zip",
    "_fls_files",
    "_require_fls",
    "_infer_engine_from_log",
    "_engine_mismatch_warning",
    "_pdf_summary",
    "_pdf_summary_cache",
    "_invalid_flat_name",
    "_em_flatten",
    "_graphics_prefixes",
    "_default_em_validator",
]
