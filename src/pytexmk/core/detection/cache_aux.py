"""检测器：轮次缓存、辅助文件快照与判定。"""

import logging
import os
import re
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from pytexmk.base.i18n import set_language

from ..indextools import INDEX_REGISTRY, IndexOptions
from ..plan import DEFAULT_INDEX_OPTIONS
from ..signals import LogFacts, count_citations_content, normalize_aux_like, read_file_content

_ = set_language("detection")


class DetectorCacheMixin:
    """轮次缓存与辅助文件读取原语。

    约定：同一轮次内同一文件只读一次；任何子进程返回或就地文件操作后由
    引擎调用 ``invalidate_cache()``，不靠 mtime 猜测缓存是否失效。
    """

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

    def invalidate_cache(self) -> None:
        """丢弃本轮一切派生结果；每次子进程返回 / 就地文件操作后必须调用。"""
        self._cache.clear()
        self._log_facts = None

    def _cached(self, kind: str, key: object, factory: Callable[[], object]):
        """按 ``(kind, key)`` 记住一次计算结果，供同一轮次的多个调用方复用。"""
        cache_key = (kind, key)
        if cache_key in self._cache:
            return self._cache[cache_key]
        value = factory()
        self._cache[cache_key] = value
        return value

    def _cached_text(self, path: str | Path) -> str:
        """同一轮次内同一路径只读一次（.aux/.log/.toc/.out 会被多处取用）。"""
        return self._cached("text", os.fspath(path), lambda: read_file_content(path))

    def _citations(self, path: str | Path) -> dict[str, int]:
        """某个 ``.aux`` 的引用计数；复用已缓存的文本，不再二次读盘。"""
        return self._cached(
            "citations",
            os.fspath(path),
            lambda: count_citations_content(self._cached_text(path)),
        )

    def _locate(self, suffix: str) -> Path:
        """定位 ``<project><suffix>``：按 ``_candidate_paths`` 的顺序取第一个存在的。

        原生目录构建（``-output-directory``）把辅助文件直接写在 auxdir 里，
        而传统流程会先把它们搬回根目录；两种布局都要能读到，所以这里做双查。
        都不存在时返回第一个候选（根目录路径），便于错误信息显示。
        """
        candidates = self._candidate_paths(suffix)
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return candidates[0]

    def _locate_named(self, name: str) -> Path:
        """按完整文件名定位辅助文件，候选顺序由构建模式决定。

        命名索引（imakeidx 的 ``author.idx``）的主干与 jobname 不同，不能复用
        ``_locate``（它只会拼 ``<jobname><suffix>``）。native 构建 / 传统构建
        的权威位置不同，切换过构建模式后两边都可能残留同名文件，因此顺序不能写死。
        """
        candidates = self._ordered_candidates(name)
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return candidates[0]

    def _ordered_candidates(self, name: str) -> tuple[Path, Path]:
        """同一辅助文件在两个位置上的候选，按当前构建模式的权威顺序排列。"""
        if self.native:
            return Path(self.auxdir) / name, Path(name)
        return Path(name), Path(self.auxdir) / name

    def _candidate_paths(self, suffix: str) -> tuple[Path, Path]:
        """辅助文件的候选路径：权威位置按构建模式决定（native → auxdir）。"""
        return self._ordered_candidates(f"{self.jobname}{suffix}")

    def _read_aux_like(self, suffix: str) -> str:
        """读取 .aux / .out / .log 等辅助文件；全部候选缺失或不可读时返回空串。

        同一轮次内按候选路径缓存：``.aux`` 一轮会被六个调用方取用，
        ``.log`` 会被七个调用方取用（历史上就是 29 次读盘 / 1.6 MB 的来源）。
        """
        for candidate in self._candidate_paths(suffix):
            try:
                if candidate.exists():
                    return self._cached_text(candidate)
            except OSError, UnicodeDecodeError:
                # 第一个候选被占用/编码异常时不要直接放弃：下一个候选（auxdir 或
                # 根目录）可能仍是可读的有效副本，继续尝试。
                continue
        return ""

    def _normalized(self, suffix: str) -> str:
        """当前 ``<jobname><suffix>`` 的归一化快照（同一轮次只算一次）。

        ``aux_changed_judgment``、``out_changed_judgment``、``state_fingerprint``
        原先各算一遍；归一化对每一行要做 4 次 ``fullmatch``，是纯 CPU 的重复劳动。
        """
        return self._cached(
            "normalized",
            suffix,
            lambda: normalize_aux_like(self._read_aux_like(suffix)),
        )


class DetectorAuxSnapshotMixin:
    """辅助文件快照、索引输入采集与变更判定。"""

    def prepare_LaTeX_output_files(self):
        aux_file_path = self._locate(".aux")
        if aux_file_path.exists():
            cite_counter = self._generate_citation_counter()
            index_aux_content_dict_old = self._index_aux_content_get()
        else:
            cite_counter = {f"{self.jobname}.aux": defaultdict(int)}
            index_aux_content_dict_old = {}
        toc_file_path = self._locate(".toc")
        toc_file = self._cached_text(toc_file_path) if toc_file_path.exists() else ""

        return cite_counter, toc_file, index_aux_content_dict_old

    def _resolve_aux_include(self, name: str) -> Path:
        """解析 ``\\@input{...}`` 里的辅助文件路径（原生构建时位于 auxdir）。"""
        candidate = Path(name)
        if candidate.exists():
            return candidate
        alt = Path(self.auxdir) / name
        return alt if alt.exists() else candidate

    def _generate_citation_counter(self):
        """统计主 ``.aux`` 与全部 ``\\@input`` 子 ``.aux`` 的引用计数。

        一轮里会被 ``prepare_LaTeX_output_files``、``bib_judgment``、
        ``_bibcite_compilations``、``_bib_engine_compilations`` 反复取用，
        因此整份结果按轮次缓存；子文件文本也走 ``_cached_text``。
        """
        return self._cached("cite_counter", "", self._collect_citation_counter)

    def _collect_citation_counter(self):
        cite_counter = {}
        file_name = f"{self.jobname}.aux"
        main_aux_path = self._locate(".aux")
        main_aux_content = self._cached_text(main_aux_path)
        cite_counter[file_name] = self._citations(main_aux_path)

        for match in re.finditer(r"\\@input\{(.*.aux)\}", main_aux_content):
            file_name = match.groups()[0]
            try:
                counter = self._citations(self._resolve_aux_include(file_name))
            except OSError:
                self.logger.info(_("文件不存在或无法读取,跳过文件: %(args)s") % {"args": file_name})
            else:
                cite_counter[file_name] = counter

        return cite_counter

    def _index_aux_content_get(self):
        """快照阶段：扫描三种索引系统，为命中的系统记录 ext_i（输入文件）旧内容。

        统一语义：快照存 ext_i，检测也比较 ext_i。
        原先 glossaries 分支误读 ext_o（输出文件）已在此修正。
        nomencl/makeidx 原先要求 ext_i 和 ext_o 两文件都存在才快照，
        现在统一改为任一触发扩展名存在即快照（与检测阶段对齐）。

        结果按轮次缓存，缓存键带上 ``bib2gls_mode``：bib2gls 下 glossaries 分支
        会被跳过，而该标记由 ``bib_judgment`` 在快照之后才刷新，两者不是同一份结果。
        """
        return self._cached("index_snapshot", self.bib2gls_mode, self._collect_index_aux_content)

    def _collect_index_aux_content(self):
        index_aux_content_dict_old: dict[str, str] = {}

        aux_path = self._locate(".aux")
        if not aux_path.exists():
            self.logger.warning(_("未找到辅助文件: ") + f"{self.jobname}.aux")
            return index_aux_content_dict_old
        main_aux = self._cached_text(aux_path)
        # glossaries 可能需要 .log（xindy language 推断）
        log_content = self._read_aux_like(".log")

        for rule in INDEX_REGISTRY:
            # bib2gls 下 glossaries 不写 .glo/.xdy，跳过快照采集
            if self.bib2gls_mode and rule.name == "glossaries":
                continue
            if not rule.trigger(self.jobname, main_aux, Path(self.auxdir)):
                continue
            for spec in rule.discover(self.jobname, main_aux, log_content, Path(self.auxdir)):
                # 快照只关心 ext_in（输入文件）的旧内容；路径统一过 _locate_named，
                # 否则 native 构建下 Auxiliary 里的 .nlo/.idx 永远快照不到，
                # 命名索引（author.idx）也会被漏掉。
                infile_path = self._locate_named(spec.in_name(self.jobname))
                if infile_path.exists():
                    index_aux_content_dict_old[infile_path.name] = self._cached_text(infile_path)

        return index_aux_content_dict_old

    def toc_changed_judgment(self, toc_file):
        file_path = self._locate(".toc")
        return file_path.exists() and self._cached_text(file_path) != toc_file

    def prepare_aux_out_snapshots(self):
        return self._read_aux_like(".aux"), self._read_aux_like(".out")

    @staticmethod
    def _normalize_aux_like(content: str) -> str:
        """兼容旧类方法入口；规则本体在 ``signals.normalize_aux_like``。"""
        return normalize_aux_like(content)

    def aux_changed_judgment(self, aux_content_old):
        current = self._normalized(".aux")
        return current != normalize_aux_like(aux_content_old)

    def out_changed_judgment(self, out_content_old):
        current = self._normalized(".out")
        return current != normalize_aux_like(out_content_old)
