"""
 =======================================================================
 ····Y88b···d88P················888b·····d888·d8b·······················
 ·····Y88b·d88P·················8888b···d8888·Y8P·······················
 ······Y88o88P··················88888b·d88888···························
 ·······Y888P··8888b···88888b···888Y88888P888·888·88888b·····d88b·······
 ········888······"88b·888·"88b·888·Y888P·888·888·888·"88b·d88P"88b·····
 ········888···d888888·888··888·888··Y8P··888·888·888··888·888··888·····
 ········888··888··888·888··888·888···"···888·888·888··888·Y88b·888·····
 ········888··"Y888888·888··888·888·······888·888·888··888··"Y88888·····
 ·······························································888·····
 ··························································Y8b·d88P·····
 ···························································"Y88P"······
 =======================================================================

 -----------------------------------------------------------------------
Author       : 焱铭
Date         : 2024-02-29 15:43:26 +0800
LastEditTime : 2025-05-15 18:37:17 +0800
Github       : https://github.com/YanMing-lxb/
FilePath     : /PyTeXMK/src/pytexmk/core/detector.py
Description  :
 -----------------------------------------------------------------------
模块职责边界（五层架构 core 层）：【6 维编译状态检测的布尔/次数计算 + 辅助文件快照读取】。
  具体职责：
    1. 6 维编译状态检测的布尔/次数计算：bib / idx / toc / aux / out / log。
    2. 辅助文件快照读取 prepare_LaTeX_output_files / prepare_aux_out_snapshots。
    3. 索引规则本身（trigger/discover/cmd_builder）在 ``core.indextools``。
  调用依赖关系拓扑：
    core.runner.CompileLaTeX 实例化 CompilationDetector 持有引用；
    core.engine.run 通过 compile_model.detector.* 调用检测方法。
  下游依赖：
    core.indextools / io.paths / base.messages / base.i18n
"""

import hashlib
import locale
import logging
import os
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from pytexmk.base.i18n import set_language

from .indextools import INDEX_REGISTRY, IndexOptions
from .plan import DEFAULT_INDEX_OPTIONS

_ = set_language("detection")

class DetectionResult(NamedTuple):
    """run_full_detection 的一站式返回值。

    原先返回 6 元组，调用方靠位置解包，新增一个维度就要同步改所有解包点；
    这里改用具名元组：仍是真 tuple（可解包、可与 tuple 比较、零额外开销），
    但调用方可以按名字取值，IDE 与类型检查也能给出提示。
    """

    dims: dict  # 6 维检测位的取值
    latex_compilation_times: int  # 后续还需编译 LaTeX 的次数
    bib_engine: str | None  # 需要运行的参考文献引擎
    index_run_cmds: list  # 需要运行的索引命令
    latex_compilation_times_bib: int  # 参考文献后还需编译的次数
    log_signature: tuple[str, ...]  # 日志签名（用于停滞检测）


class BibEngine(StrEnum):
    """参考文献引擎名。

    过去 bib_engine 在双处用裸字符串 "biber" / "bibtex" 赋值，拼错只能等运行时
    静默走到错误分支；改成 StrEnum 后拼写错误在导入期即报错，且因为继承 str，
    日志输出、`==` 比较、把值传给命令行（argv 列表）时仍与旧字符串完全等价。
    """

    BIBER = "biber"
    BIBTEX = "bibtex"




BIBER_PATTERN = re.compile(r"\\abx@aux@refcontext")
BIBTEX_PATTERN = re.compile(r"\\bibdata")

BIBER_BIB_PATTERN = re.compile(r"<bcf:datasource[^>]*>\s*(.*?)\s*</bcf:datasource>")
BIBTEX_BIB_PATTERN = re.compile(r"\\bibdata\{(.*)\}")
BIBTEX_STYLE_PATTERN = re.compile(r"\\bibstyle\{([^}]*)\}")

# ── bib2gls (glossaries-extra) 检测 ──────────────────────────────
# bib2gls 是 glossaries-extra 的后端，必须配合 biber 使用。
# 它在 .aux 中写 \glsxtr@record 标记、在 .bcf 中写 bcf:glossary 元素。
# 检测到这些标记时，bib 维度的 biber 分支行为不变（都是 times_bib=2），
# 但 idx 维度的快照需纳入 .glg/.gls2 等 bib2gls 输出文件。
BIB2GLS_AUX_PATTERN = re.compile(r"\\glsxtr@record")
BIB2GLS_BCF_PATTERN = re.compile(r"<bcf:glossary", re.IGNORECASE)

# 三种引用命令：Biber / BibTeX / thebibliography
_CITE_PATTERNS = (
    re.compile(r"\\abx@aux@cite{.*?}\{(.*)\}"),  # Biber
    re.compile(r"\\citation\{(.*)\}"),  # BibTeX
    re.compile(r"\\bibcite\{(.*?)\}"),  # thebibliography
)

# 三条“永久信号”预编译后同时用于 rerun 检测与 residual_warnings，
# 避免同一个正则字面量在业务函数里再写一遍。
_RERUN_UNDEFINED_REFERENCES = re.compile(r"LaTeX Warning: There were undefined references\.")
_RERUN_UNDEFINED_CITATION = re.compile(r"LaTeX Warning: Citation .* undefined")
_RERUN_MULTIPLY_DEFINED_LABELS = re.compile(r"LaTeX Warning: There were multiply-defined labels\.")

# ── LaTeX log 中触发额外编译的警告模式 ──────────────────────────────
# 每条为 (包名, 正则)：
#   包名 = None  → 通用警告（LaTeX 核心引擎产生，任何项目都可能出现，始终检查）
#   包名 = str   → 包专属警告（仅当 log 中出现该包时才检查，避免无用扫描）
# 正则按警告出现频率排序，高频通用模式靠前可提前短路返回 True。
RERUN_LOG_PATTERNS: list[tuple[str | None, re.Pattern[str]]] = [
    # ── 通用模式（LaTeX 核心引擎，始终检查）─────────────────────────
    (None, _RERUN_UNDEFINED_REFERENCES),
    (None, re.compile(r"LaTeX Warning: Label\(s\) may have changed\. Rerun to get cross-references right\.")),
    (None, _RERUN_UNDEFINED_CITATION),
    (None, _RERUN_MULTIPLY_DEFINED_LABELS),
    (None, re.compile(r"Package lastpage Warning: Rerun to get the references right")),
    (None, re.compile(r"Package rerunfilecheck Warning: .* Rerun")),
    # ── 参考文献相关包 ─────────────────────────────────────────────
    ("biblatex", re.compile(r"Package biblatex Warning: Please .* rerun LaTeX", re.IGNORECASE)),
    ("biblatex", re.compile(r"Package biblatex Warning: Please \(re\)run Biber", re.IGNORECASE)),
    # ── 索引与术语表相关包 ──────────────────────────────────────────
    ("glossaries", re.compile(r"Package glossaries Warning: .* rerun", re.IGNORECASE)),
    ("glossaries", re.compile(r"Glossary entries? have changed\.? .* rerun LaTeX", re.IGNORECASE)),
    ("glossaries", re.compile(r"Acronyms entries have changed", re.IGNORECASE)),
    ("nomencl", re.compile(r"Please \(re\)run LaTeX to get the nomenclature entries right", re.IGNORECASE)),
    ("makeidx", re.compile(r"Please \(re\)run LaTeX to get the index entries right", re.IGNORECASE)),
    # 独立 acro / acronym 包（它们不使用 glossaries，各自有 rerun 提示）
    ("acro", re.compile(r"Package acro Warning: .* rerun", re.IGNORECASE)),
    ("acro", re.compile(r"Package acro Warning: .* entries? (have )?changed", re.IGNORECASE)),
    ("acronym", re.compile(r"Package acronym Warning: .* rerun", re.IGNORECASE)),
    # ── 目录与书签相关包 ─────────────────────────────────────────────
    ("hyperref", re.compile(r"Package hyperref Warning: .* rerun", re.IGNORECASE)),
    ("tocloft", re.compile(r"Package tocloft Warning: .* rerun", re.IGNORECASE)),
    ("titlesec", re.compile(r"Package titlesec Warning: .* rerun", re.IGNORECASE)),
    ("fancyhdr", re.compile(r"Package fancyhdr Warning: .* rerun", re.IGNORECASE)),
    # ── 其他常见需要 rerun 的包 ─────────────────────────────────────
    ("cleveref", re.compile(r"Package cleveref Warning: .* rerun", re.IGNORECASE)),
    ("enumitem", re.compile(r"Package enumitem Warning: .* rerun", re.IGNORECASE)),
    ("float", re.compile(r"Package float Warning: .* rerun", re.IGNORECASE)),
    ("tablefootnote", re.compile(r"Package tablefootnote Warning: .* rerun", re.IGNORECASE)),
]

# 具体未定义引用/引用的条目，用于日志签名差分：
# 签名不仅记录“命中了哪类警告”，还记录“具体是哪个引用键未解析”，
# 使跨轮差分能识别警告集合的实质变化，而不是仅凭“存在与否”判断。
_UNDEFINED_REF_PATTERN = re.compile(r"LaTeX Warning: (?:Reference|Citation) `([^']+)'")

# ── 永久性信号分类 ──────────────────────────────────────────────────────
# 只取决于源文件、再编译也消不掉的信号。它们只能靠改源码解决，绝不能拿来
# 当作"还需要再编一轮"的理由 —— 否则一个写错的 \cref 就能让收敛循环空转到
# 安全上限。这是省掉"确认轮"的关键依据（见 classify_signals）。
_PERMANENT_SIGNAL_PATTERNS = frozenset(
    {
        _RERUN_UNDEFINED_REFERENCES.pattern,
        _RERUN_UNDEFINED_CITATION.pattern,
        _RERUN_MULTIPLY_DEFINED_LABELS.pattern,
    }
)

#: 由上面的正则文本直接推导出的签名 token 集合（``pat{idx}`` 形式）。
#: 用推导而不是手写下标，避免 RERUN_LOG_PATTERNS 顺序调整时分类错位。
_PERMANENT_PATTERN_TOKENS: frozenset[str] = frozenset(
    f"pat{idx}"
    for idx, (_pkg, _pattern) in enumerate(RERUN_LOG_PATTERNS)
    if _pattern.pattern in _PERMANENT_SIGNAL_PATTERNS
)

# ── .aux/.out 归一化用常量（逐行调用，必须预编译） ──────────────────────
#: 第一个"前面不是反斜杠"的 % 起为注释；`\%` 是转义百分号，不切。
_COMMENT_SPLIT = re.compile(r"(?<!\\)%")
#: 这些行不携带任何引用/版面信息，比对时直接丢掉
_RELAX_TOKENS = frozenset({r"\relax", r"\relax{}"})
#: 每次编译都会变化、与"内容是否真的变了"无关的噪声行
_AUX_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\\bookmarksetup\{.*\}"),
    re.compile(r"\\@outlinefile\s*\{.*\}"),
    re.compile(r"\\[gx]def\s*\\@abspage@last\{.*\}"),
    re.compile(r"\\global\\\@namedef\{ver@.*\}\{.*\}"),
)



def _read_file_content(path: str | Path) -> str:
    """容错读取 LaTeX 辅助文件内容，避免因编码不同导致编译检测崩溃。

    中文字典类文档（如 CTeX/cct 的 GBK 方案）生成的 .aux/.toc/.out 等
    辅助文件常为本地编码（Windows 中文环境为 cp936），并非 UTF-8。此处
    优先严格按 UTF-8 解码，失败则退回本地编码，最后再以 errors="replace"
    兜底，保证检测阶段的快照与重读永不因解码异常中断。

    本地编码取自 3.15 新增的标准库函数 ``locale.getencoding()``（取代
    ``locale.getpreferredencoding(False)``）：后者属于新的软弃用模块 locale，
    而 getencoding() 只回答「本地编码是什么」这一件事，不经过 GUI 首选项探测，
    也不会在 3.15 下触发 DeprecationWarning。
    """
    data = Path(path).read_bytes()
    local_encoding = locale.getencoding()
    # 本地编码就是 UTF-8（POSIX 默认 / UTF-8 模式）时无需重复尝试
    for enc in dict.fromkeys(("utf-8", local_encoding)):
        try:
            return data.decode(enc)
        except UnicodeDecodeError, LookupError:
            continue
    return data.decode("utf-8", errors="replace")


def _stable_digest(content: str) -> bytes:
    """把辅助文件内容压成固定长度摘要，供 state_fingerprint 比较。

    直接拼接全文会让指纹长度随项目规模增长，且比较时仍需逐字节扫描；
    这里只取 SHA-256，既保证跨轮比较准确，也把指纹长度固定下来。
    """
    return hashlib.sha256(content.encode("utf-8", errors="replace")).digest()


def _count_citations_content(aux_content: str) -> dict[str, int]:
    """统计一段 ``.aux`` 文本里各引用键的出现次数（纯函数，便于缓存复用）。"""
    counter: dict[str, int] = defaultdict(int)
    for pattern in _CITE_PATTERNS:
        for match in pattern.finditer(aux_content):
            counter[match.group(1)] += 1
    return counter


def _count_citations(file_name):
    """读取 ``.aux`` 文件并统计引用（保留旧接口：读文件 + 计数）。"""
    return _count_citations_content(_read_file_content(file_name))


_PACKAGE_MATCHER = re.compile(r"Package ([a-zA-Z][a-zA-Z0-9-]*)", re.IGNORECASE)


def _extract_loaded_packages(log_content: str) -> set[str]:
    """从 LaTeX .log 中提取实际加载过的包名集合（小写归一化）。

    原理：LaTeX 在加载每个包时都会输出形如
      "Loading package glossaries on input line 42."
    的日志行，而包专属警告也以 "Package <名> Warning:" 开头。
    这里用宽松正则扫描所有出现过的包名片段，然后小写归一化做集合判断。
    """
    return {m.group(1).lower() for m in _PACKAGE_MATCHER.finditer(log_content)}


@dataclass(frozen=True, slots=True)
class LogFacts:
    """一次日志分析的全部结论（签名 / 分类 / 残留提示）。

    历史上 ``log_rerun_signature``、``classify_signals``、``state_fingerprint``、
    ``residual_warnings`` 各自把同一份 ``.log`` 重新读一遍并重扫 21 条正则；
    现在同一轮次内只算一次，四个调用方共享。字段顺序即对外语义顺序。
    """

    signature: tuple[str, ...]
    permanent: tuple[str, ...]
    transient: tuple[str, ...]
    residual: tuple[str, ...]


class CompilationDetector:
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
        # native=True 时辅助文件的权威位置是 auxdir；False 时是项目根目录。
        # 两种布局的旧文件可能同时存在（切换过 --native / --no-native 之后），
        # 谁是权威必须由构建模式决定，不能一律"CWD 优先"。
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

        # ── 轮次缓存 ────────────────────────────────────────────────────
        # 作用域由编译引擎显式管理：文件只会在子进程（xelatex / biber /
        # makeindex …）或就地搬移时改变，引擎在那些边界调用 invalidate_cache()。
        # 不在缓存键里猜 mtime：HFS+ 的 mtime 只有秒级精度，网络盘还会漂移。
        self._cache: dict[tuple[object, ...], object] = {}
        self._log_facts: LogFacts | None = None

    # ------------------------------------------------------------ 轮次缓存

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
        return self._cached("text", os.fspath(path), lambda: _read_file_content(path))

    def _citations(self, path: str | Path) -> dict[str, int]:
        """某个 ``.aux`` 的引用计数；复用已缓存的文本，不再二次读盘。"""
        return self._cached(
            "citations",
            os.fspath(path),
            lambda: _count_citations_content(self._cached_text(path)),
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

    def _resolve_bib_files(self, raw: str, suffix: str = ".bib") -> list[Path]:
        """把 .aux/.bcf 里声明的文献数据名解析成真实存在的 .bib 文件。

        ``\\bibdata{References}`` 只给出不带扩展名的名字（还可能用逗号分隔多个），
        直接 ``Path("References").exists()`` 永远是 False，这正是历史上
        "文献检测一直要求重编译、编译次数冲到上限" 的根因。这里按
        ``<name>.bib`` → ``<name>`` 的顺序逐个探测。
        """
        resolved: list[Path] = []
        for name in str(raw).split(","):
            name = name.strip()
            if not name:
                continue
            for candidate in (Path(f"{name}{suffix}"), Path(name)):
                if candidate.is_file():
                    resolved.append(candidate)
                    break
        return resolved

    def _bib_output_path(self) -> Path | None:
        """返回当前已存在的 .bbl（先项目根目录，再 auxdir）。"""
        for candidate in self._candidate_paths(".bbl"):
            if candidate.is_file():
                return candidate
        return None

    def _bib_needs_refresh(self, styles: list[Path]) -> bool:
        """.bbl 缺失或早于本地文献输入、样式时重新生成。"""
        bbl_path = self._bib_output_path()
        if bbl_path is None:
            return True
        try:
            bbl_mtime = bbl_path.stat().st_mtime_ns
        except OSError:
            return True
        for bib_path in (*self.bib_files, *styles):
            try:
                if bib_path.stat().st_mtime_ns > bbl_mtime:
                    return True
            except OSError:
                continue
        return False

    def bib_judgment(self, old_cite_counter):
        """判断文献维度需要多少次额外编译。

        返回 ``(bib_engine, latex_compilation_times, target_name_bib)``。
        判断顺序（任何一步判定"已稳定"都会立刻归零，避免无休止重编译）：

            1. 没有文献引擎 → 交给 ``\\bibcite`` 计数比较
            2. 找不到任何 .bib 数据文件 → 归零并告警（bibtex 无法产出 .bbl，
               继续重跑只会把编译次数推到上限）
            3. 引用计数稳定 且 .bbl 存在 且 日志无 "No file *.bbl" /
               "Citation undefined" 且 .bbl 不比 .bib 旧 → 归零
            4. 其余情况 → 需要 2 次（跑一次 bibtex/biber + 重新编译）
        """
        self.bib2gls_mode = False  # bib2gls (glossaries-extra) 检测标记
        self.bib_files = []

        aux_content, bcf_content = self._read_bib_inputs()
        if aux_content is None:
            return None, 0, None

        bib_engine, target_name_bib = self._detect_bib_engine(aux_content, bcf_content)
        if bib_engine is None:
            if self.bib2gls_mode:
                # 纯 bib2gls：.glstex 由 bib2gls 生成，之后至少两轮 LaTeX 才能
                # 把术语表排进 PDF（一轮读入 .glstex、一轮收敛交叉引用/页码）
                self.logger.info(_("检测到 bib2gls 术语表（record 模式），将调用 bib2gls"))
                return None, 2, None
            return None, self._bibcite_compilations(aux_content, old_cite_counter), None

        self.bib_files = self._resolve_bib_files(self.bib_file)
        styles = []
        if bib_engine == BibEngine.BIBTEX:
            styles = self._resolve_bib_files(",".join(BIBTEX_STYLE_PATTERN.findall(aux_content)), ".bst")
        return bib_engine, self._bib_engine_compilations(bib_engine, old_cite_counter, styles), target_name_bib

    def _read_bib_inputs(self) -> tuple[str | None, str]:
        """读取 .aux 与（存在时的）.bcf 内容；.aux 缺失返回 ``(None, "")``。"""
        aux_file_path = self._locate(".aux")
        if not aux_file_path.exists():
            self.logger.warning(_("未找到辅助文件: ") + f"{self.jobname}.aux")
            return None, ""
        aux_content = self._cached_text(aux_file_path)
        bcf_file_path = self._locate(".bcf")
        bcf_content = self._cached_text(bcf_file_path) if bcf_file_path.exists() else ""
        return aux_content, bcf_content

    def _detect_bib_engine(self, aux_content: str, bcf_content: str):
        """从 .aux/.bcf 判定 biber/bibtex，并设置 bib2gls 标记与 bib_file。"""
        bib_engine = None
        target_name_bib = None

        # bib2gls（glossaries-extra 的 record 模式）检测**不能**嵌在 biber 分支里：
        # record 模式只在 .aux 里写 \glsxtr@record，不会写 \abx@aux@refcontext
        # （那是 biblatex/biber 的标记），因此"只做术语表、不做文献"的项目
        # 以前既匹配不到 biber 分支、也永远不会被识别成 bib2gls 项目，
        # 术语表既不交给 makeindex/xindy、也不交给 bib2gls，静默为空。
        if BIB2GLS_AUX_PATTERN.search(aux_content) or (bcf_content and BIB2GLS_BCF_PATTERN.search(bcf_content)):
            self.bib2gls_mode = True

        match_biber = BIBER_PATTERN.search(aux_content)
        match_bibtex = BIBTEX_PATTERN.search(aux_content)
        if match_biber:
            if bcf_content:
                datasources = [item.strip() for item in BIBER_BIB_PATTERN.findall(bcf_content) if item.strip()]
                if datasources:
                    self.bib_file = ",".join(datasources)
                    bib_engine = BibEngine.BIBER
        elif match_bibtex:
            match_bibtex_bib = BIBTEX_BIB_PATTERN.search(aux_content)
            if match_bibtex_bib:
                self.bib_file = match_bibtex_bib.group(1)
                bib_engine = BibEngine.BIBTEX

        if bib_engine is not None:
            target_name_bib = bib_engine
        return bib_engine, target_name_bib

    def _bibcite_compilations(self, aux_content: str, old_cite_counter) -> int:
        """thebibliography 环境：只按 ``\\bibcite`` 计数判断是否再编一次。"""
        if re.search(r"\\bibcite", aux_content):
            return 0 if old_cite_counter == self._generate_citation_counter() else 1
        return 0

    def _bib_engine_compilations(self, bib_engine, old_cite_counter, styles: list[Path]) -> int:
        """有 biber/bibtex 引擎时，按 .bbl 存在性、引用计数与日志决定 0/2 次。"""
        citations_stable = old_cite_counter == self._generate_citation_counter()
        log_content = self._read_log_content()
        bbl_missing = bool(re.search(rf"No file {re.escape(self.jobname)}\.bbl", log_content))
        cite_undefined = bool(re.search(r"LaTeX Warning: Citation .* undefined", log_content))

        if not self.bib_files:
            # 声明了文献引擎却找不到任何 .bib 数据文件：bibtex/biber 无法产出 .bbl。
            # 此时继续要求额外编译只会把次数推到安全上限，因此归零并由最终报告提示。
            self.logger.warning(
                _("未找到参考文献数据文件(.bib): %(args)s，已跳过 %(engine)s 调用")
                % {"args": self.bib_file or "?", "engine": bib_engine}
            )
            return 0
        if citations_stable and not bbl_missing and not cite_undefined and not self._bib_needs_refresh(styles):
            return 0
        return 2

    def _index_changed_judgment(self, index_aux_content_dict_old, index_aux_infile, index_aux_outfile):
        """判断单次索引是否需要重跑。

        规则（顺序很重要）：
            1. 输入文件（.nlo/.glo/.idx）不存在 → 没有可索引内容，返回 False
            2. 输出文件（.nls/.gls/.ind）不存在 → 索引从未生成，需要重跑
            3. 输入内容与快照不同 → 需要重跑
            4. 其余 → 无需重跑

        历史实现把"输出文件缺失"和"输入文件缺失"合并处理，导致输入文件
        尚未生成时也返回 True，使 idx 维度长期非零、循环无法收敛。
        入参是完整文件名（如 ``author.idx`` / ``main.nlo``），命名索引与
        jobname 不同的主干因此也能正确判定。
        """
        infile_path = self._locate_named(index_aux_infile)
        outfile_path = self._locate_named(index_aux_outfile)
        if not infile_path.exists():
            return False
        if not outfile_path.exists():
            return True
        file_content = self._cached_text(infile_path)
        # 用 .get() 而非 dict[key]，避免快照/检测触发条件不一致导致 KeyError
        return index_aux_content_dict_old.get(index_aux_infile, "") != file_content

    def index_judgment(self, index_aux_content_dict_old):
        """检测阶段：统一遍历注册表，为命中的系统决定是否需要重跑索引。"""
        run_index_list_cmd: list[list[str]] = []

        # 一次性读 .aux + .log，供所有规则的 trigger / discover 复用
        main_aux = ""
        aux_path = self._locate(".aux")
        if aux_path.exists():
            main_aux = self._cached_text(aux_path)
        log_content = self._read_aux_like(".log")

        for rule in INDEX_REGISTRY:
            # bib2gls 下 glossaries 的条目由 biber 处理，跳过 makeindex/xindy 调用
            if self.bib2gls_mode and rule.name == "glossaries":
                continue
            if not rule.trigger(self.jobname, main_aux, Path(self.auxdir)):
                continue
            for spec in rule.discover(self.jobname, main_aux, log_content, Path(self.auxdir)):
                make_index = self._index_changed_judgment(
                    index_aux_content_dict_old,
                    spec.in_name(self.jobname),
                    spec.out_name(self.jobname),
                )
                if make_index:
                    command = rule.cmd_builder(self.jobname, spec, self.index_options)
                    # makeglossaries 一次处理全部类型；相同命令只保留一条
                    if command not in run_index_list_cmd:
                        run_index_list_cmd.append(command)

        return run_index_list_cmd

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

    def prepare_aux_out_snapshots(self):
        return self._read_aux_like(".aux"), self._read_aux_like(".out")

    @staticmethod
    def _normalize_aux_like(content: str) -> str:
        if not content:
            return ""
        stripped_lines: list[str] = []
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("%"):
                continue
            # 去掉行内注释：第一个"前面不是反斜杠"的 %（等价于旧的手写扫描）
            line = _COMMENT_SPLIT.split(line, maxsplit=1)[0].strip()
            if not line or line in _RELAX_TOKENS:
                continue
            if any(p.fullmatch(line) for p in _AUX_NOISE_PATTERNS):
                continue
            stripped_lines.append(line)
        return "\n".join(stripped_lines)

    def _normalized(self, suffix: str) -> str:
        """当前 ``<jobname><suffix>`` 的归一化快照（同一轮次只算一次）。

        ``aux_changed_judgment``、``out_changed_judgment``、``state_fingerprint``
        原先各算一遍；归一化对每一行要做 4 次 ``fullmatch``，是纯 CPU 的重复劳动。
        """
        return self._cached(
            "normalized",
            suffix,
            lambda: self._normalize_aux_like(self._read_aux_like(suffix)),
        )

    def aux_changed_judgment(self, aux_content_old):
        current = self._normalized(".aux")
        return current != self._normalize_aux_like(aux_content_old)

    def out_changed_judgment(self, out_content_old):
        current = self._normalized(".out")
        return current != self._normalize_aux_like(out_content_old)

    def _read_log_content(self, log_path=None) -> str:
        """读取 .log 内容；文件缺失或读取异常时返回空串。"""
        if log_path is None:
            return self._read_aux_like(".log")
        try:
            return self._cached_text(Path(log_path))
        except OSError, UnicodeDecodeError:
            return ""

    # ------------------------------------------------------------ 日志事实

    def log_facts(self, log_path=None) -> LogFacts:
        """一次算出日志的签名、permanent/transient 分类与残留提示。

        缺省路径（当前 ``<jobname>.log``）按轮次缓存；显式传入 ``log_path`` 时
        直接即时计算，不污染当前轮次的缓存（供测试/诊断单次分析使用）。
        """
        if log_path is not None:
            return self._analyze_log(self._read_log_content(log_path))
        if self._log_facts is None:
            self._log_facts = self._analyze_log(self._read_log_content())
        return self._log_facts

    def _analyze_log(self, log_content: str) -> LogFacts:
        """对一份日志文本做唯一一次扫描，返回全部事实（顺序与旧实现一致）。"""
        if not log_content:
            return LogFacts((), (), (), ())

        loaded_pkgs = _extract_loaded_packages(log_content)

        matched: set[str] = set()
        for idx, (pkg_name, pattern) in enumerate(RERUN_LOG_PATTERNS):
            if pkg_name is not None and pkg_name not in loaded_pkgs:
                continue
            if pattern.search(log_content):
                matched.add(f"pat{idx}")
        for match in _UNDEFINED_REF_PATTERN.finditer(log_content):
            matched.add(f"undef:{match.group(1)}")
        signature = tuple(sorted(matched))

        permanent: list[str] = []
        transient: list[str] = []
        for token in signature:
            if token.startswith("undef:") or token in _PERMANENT_PATTERN_TOKENS:
                permanent.append(token)
            else:
                transient.append(token)

        return LogFacts(
            signature=signature,
            permanent=tuple(sorted(permanent)),
            transient=tuple(sorted(transient)),
            residual=tuple(self._residual_messages(log_content)),
        )

    @staticmethod
    def _residual_messages(log_content: str) -> list[str]:
        """“再编译也消不掉”的提示文案；只读同一份日志文本。"""
        messages: list[str] = []
        undefined_refs = sorted({m.group(1) for m in _UNDEFINED_REF_PATTERN.finditer(log_content)})
        if undefined_refs:
            preview = ", ".join(undefined_refs[:5])
            if len(undefined_refs) > 5:
                preview += ", ..."
            messages.append(
                _("未定义的交叉引用 %(count)s 个: %(keys)s") % {"count": str(len(undefined_refs)), "keys": preview}
            )
        if _RERUN_UNDEFINED_CITATION.search(log_content):
            messages.append(_("存在未定义的文献引用（.bib 中缺少对应条目）"))
        if _RERUN_MULTIPLY_DEFINED_LABELS.search(log_content):
            messages.append(_("存在重复定义的标签"))
        return messages

    def log_rerun_signature(self, log_path=None) -> tuple[str, ...]:
        """返回本轮 .log 命中的重编译警告签名（去重排序的元组）。

        签名供 compile_engine 跨轮差分：签名相同表示警告集合未发生变化，
        签名不同表示出现了新的 / 消失的警告。仅记录“命中了哪类警告”不足以
        识别实质变化，因此额外纳入具体的未定义引用 / 引用键。

        仅检查两类模式：
          1. 通用模式（包名=None）—— LaTeX 核心引擎产生，任何项目都可能出现
          2. 包专属模式（包名=str）—— 先确认 log 中出现过该包名再匹配正则，
             避免对未加载包做无用扫描
        .log 文件不存在时返回空元组（视作 log 维度未启用，调用方应标 -1）。
        """
        return self.log_facts(log_path).signature

    def classify_signals(self, log_path=None) -> dict[str, list[str]]:
        """把日志信号分成 ``permanent``（再编译也消不掉）与 ``transient``（有望消除）。

        区分依据是"这条警告是否只取决于源文件本身"：

        * ``permanent`` —— 未定义引用 / 未定义文献引用 / 重复标签 / ``Citation
          ... undefined``。只要源文件不改写，LaTeX 每轮都会原样警告，重编译
          纯粹空转。这类信号**不得**参与"还需再编译几次"的决策。
        * ``transient`` —— 跨轮次引用类警告（``Label(s) may have changed``、
          ``Rerun to get cross-references right``、上一次运行留下的未解析引用
          等）。它们会随 .aux 轮次推进而消失，是"还该不该再编一轮"的正当依据。

        这个分类是省掉"确认轮"的关键：只有当所有变更维度归零、且剩下的是
        permanent 信号时，才能断定"再编译无意义"，而不必真编一轮去看。
        """
        facts = self.log_facts(log_path)
        if not facts.signature:
            return {"permanent": [], "transient": []}
        return {"permanent": list(facts.permanent), "transient": list(facts.transient)}

    def residual_warnings(self) -> list[str]:
        """返回当前 .log 中"再编译也无法消除"的警告摘要，供最终报告展示。

        未定义引用 / 未定义文献这类警告只要源文件不改就永远存在，
        它们不是编译流程的问题，但用户需要知道成品 PDF 里可能有 [?]。
        """
        return list(self.log_facts().residual)

    def aux_signature(self) -> str:
        """当前 .aux 内容摘要，用于避免同一状态下重复调用 bibtex/biber。

        bibtex/biber 的输入就是 .aux（biber 还看 .bcf），只要 .aux 没变，
        再跑一次得到的 .bbl 完全相同，因此可以直接跳过。
        """
        digest = hashlib.sha256()
        for suffix in (".aux", ".bcf"):
            for candidate in self._candidate_paths(suffix):
                if candidate.is_file():
                    digest.update(suffix.encode("utf-8"))
                    digest.update(_stable_digest(self._cached_text(candidate)))
                    break
        return digest.hexdigest()

    def _update_index_digest(self, digest) -> None:
        """把各索引系统的输入文件内容喂进 digest（两处指纹共用同一口径）。"""
        for name, content in sorted(self._index_aux_content_get().items()):
            digest.update(name.encode("utf-8"))
            digest.update(_stable_digest(content))

    def index_signature(self) -> str:
        """当前索引输入文件的内容摘要，用于避免重复执行 makeindex/xindy。"""
        digest = hashlib.sha256()
        self._update_index_digest(digest)
        return digest.hexdigest()

    def state_fingerprint(self) -> str:
        """计算"本轮可推进状态"指纹，用于判断再编译一次是否可能改变任何东西。

        只纳入真正会驱动重编译的产物：.aux/.out/.toc 的归一化内容、
        各索引系统的输入文件、.log 警告签名、.bbl 的存在性与时间戳。
        两轮指纹相同 ⇒ 再跑一次 LaTeX 也不会产生任何差异，循环应当收敛。

        与逐维 dims 判断相比，指纹是"整体是否原地踏步"的最终裁判：
        即使某个维度因为特殊宏包 churn 一直非零，只要所有产物都不再变化，
        继续编译也只是浪费时间。
        """
        digest = hashlib.sha256()
        for suffix in (".aux", ".out", ".toc"):
            digest.update(suffix.encode("utf-8"))
            digest.update(_stable_digest(self._normalized(suffix)))
        self._update_index_digest(digest)
        for item in self.log_rerun_signature():
            digest.update(item.encode("utf-8"))
        bbl_path = self._bib_output_path()
        if bbl_path is not None:
            try:
                digest.update(f"bbl:{bbl_path.stat().st_size}".encode())
            except OSError:
                digest.update(b"bbl:?")
        return digest.hexdigest()

    def run_full_detection(
        self, *, cite_counter_old, toc_file_old, index_aux_content_old, aux_content_old, out_content_old
    ):
        """六维状态检测聚合接口（FR-A5 Task 2.3）。一次性返回 (dims, next_extra, bib_engine, index_run_cmds, times_bib, log_signature)。

        返回：
            dims: dict[str, int]
                每个维度取值语义：
                  -1 = 未启用（项目未使用该功能模块，跳过检测报告）
                   0 = 启用且状态稳定
                  1+ = 启用且需要额外编译的次数
                键集合：bib / idx / toc / aux / out / log
            next_extra: int
                max(启用维度) 的仍需额外 LaTeX 编译次数，供 compile_engine while 收敛判断。
                仅计算 dim>=0 的维度，未启用维度不参与 max。
            bib_engine: str|None
                BibTeX/Biber 引擎名，供 compile_engine 内 schedule 决定是否调用 compile_bib。
            times_bib: int
                bib 维度需要的 LaTeX 额外次数（供调用方复用，dim 中已编码相同值）。
            index_run_cmds: list
                index 维度的实际执行命令列表，空列表表示无需执行索引编译。
            log_signature: tuple[str, ...]
                本轮 .log 命中的重编译警告签名（供 compile_engine 跨轮差分）。
        """
        bib_engine, times_bib, _name_target = self.bib_judgment(cite_counter_old)
        index_run_cmds = self.index_judgment(index_aux_content_old)
        times_toc = 1 if self.toc_changed_judgment(toc_file_old) else 0
        aux = 1 if self.aux_changed_judgment(aux_content_old) else 0
        out = 1 if self.out_changed_judgment(out_content_old) else 0
        log_signature = self.log_rerun_signature()
        log_rerun = bool(log_signature)

        # ── 按需检测：判断各维度是否被项目实际启用 ──────────────────────
        # 未启用的维度标记 -1，后续 dims 和 next_extra 都跳过它们。
        # 判断策略：
        #   bib   → .aux 存在 且 有 bibliography 引擎标记（biblatex/bibtex/thebibliography）
        #   idx   → 任一索引系统的 trigger 扩展名文件存在
        #   toc   → .toc 文件存在
        #   aux   → LaTeX 每次编译必生成 .aux，始终启用
        #   out   → .out 文件存在（hyperref 加载后才生成）
        #   log   → .log 文件存在
        aux_path = self._locate(".aux")
        aux_exists = aux_path.exists()

        main_aux = ""
        bib_enabled = False
        if aux_exists:
            main_aux = self._cached_text(aux_path)
            bib_enabled = bool(
                BIBER_PATTERN.search(main_aux) or BIBTEX_PATTERN.search(main_aux) or re.search(r"\\bibcite", main_aux)
            )

        idx_enabled = any(rule.trigger(self.jobname, main_aux, Path(self.auxdir)) for rule in INDEX_REGISTRY)

        toc_enabled = self._locate(".toc").exists()

        out_enabled = self._locate(".out").exists()

        log_enabled = self._locate(".log").exists()

        dims = {
            "bib": (times_bib if bib_enabled else -1),
            "idx": ((1 if len(index_run_cmds) > 0 else 0) if idx_enabled else -1),
            "toc": (times_toc if toc_enabled else -1),
            "aux": aux,  # 始终启用
            "out": (out if out_enabled else -1),
            "log": ((1 if log_rerun else 0) if log_enabled else -1),
        }
        # next_extra 只聚合启用维度的最大值，-1 不参与计算
        next_extra = max((v for v in dims.values() if v >= 0), default=0)
        return DetectionResult(
            dims=dims,
            latex_compilation_times=next_extra,
            bib_engine=bib_engine,
            index_run_cmds=index_run_cmds,
            latex_compilation_times_bib=times_bib,
            log_signature=log_signature,
        )
