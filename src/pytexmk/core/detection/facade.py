"""检测器 facade：按缓存/快照/文献/索引/日志组合 mixin。"""

import logging
from pathlib import Path

from ..shared.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from ..shared.signals import LogFacts
from .bib import DetectorBibMixin
from .cache_aux import DetectorAuxSnapshotMixin, DetectorCacheMixin
from .index import DetectorIndexMixin
from .log import DetectorLogMixin


class CompilationDetector(
    DetectorCacheMixin,
    DetectorAuxSnapshotMixin,
    DetectorBibMixin,
    DetectorIndexMixin,
    DetectorLogMixin,
):
    """六维检测 facade：方法按缓存/快照/文献/索引/日志拆到 mixin，公开 API 不变。"""

    def __init__(
        self,
        project_name,
        compiled_program,
        out_files,
        aux_files,
        outdir,
        auxdir,
        non_quiet,
        MRO,
        jobname=None,
        native=True,
        index_options: IndexOptions = DEFAULT_INDEX_OPTIONS,
    ):
        self.logger = logging.getLogger(__name__)

        self.project_name = project_name
        # jobname 决定 .aux/.log/.toc 等辅助文件名；--jobname 时与源主文件名不同
        self.jobname = jobname or project_name
        self.native = bool(native)
        self.compiled_program = compiled_program
        self.out_files = out_files
        self.aux_files = aux_files
        self.auxdir = auxdir
        self.outdir = outdir
        self.non_quiet = non_quiet
        self.MRO = MRO
        #: 索引系统的可配置项（原模块级 _INDEX_OPTIONS；现随构建计划传入）。
        self.index_options = index_options

        self.bib_file = ""
        self.bib_files: list[Path] = []
        self.bib2gls_mode = False  # bib2gls (glossaries-extra) 标记，由 bib_judgment 刷新

        self._cache: dict[tuple[object, ...], object] = {}
        self._log_facts: LogFacts | None = None

