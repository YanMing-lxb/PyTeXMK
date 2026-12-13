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
FilePath     : /PyTeXMK/src/pytexmk/core/shared/signals.py
Description  :
 -----------------------------------------------------------------------
模块职责边界（五层架构 core 层）：【日志信号分类、正则表与辅助文件读取原语】。
  具体职责：
    1. 6 维编译状态检测的布尔/次数计算：bib / idx / toc / aux / out / log。
    2. 辅助文件快照读取 prepare_LaTeX_output_files / prepare_aux_out_snapshots。
    3. 索引规则本身（trigger/discover/cmd_builder）在 ``core.tools.indextools``。
  调用依赖关系拓扑：
    core.detection.CompilationDetector 单向依赖本模块；本模块不 import 检测器。
  下游依赖：
    core.tools.indextools / io.paths / base.messages / base.i18n
"""

import hashlib
import locale
import re
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple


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
# 键组内允许逗号（BibTeX 的 ``\citation{a,b}`` 是两条引用），统一切开后计数，
# 避免"同一批引用被写成一行还是多行"影响稳定性判定。
_CITE_PATTERNS = (
    re.compile(r"\\abx@aux@cite\{[^{}]*\}\{([^{}]*)\}"),  # Biber
    re.compile(r"\\citation\{([^{}]*)\}"),  # BibTeX
    re.compile(r"\\bibcite\{([^{}]*)\}"),  # thebibliography
)

# 三条“永久信号”预编译后同时用于 rerun 检测与 residual_warnings，
# 避免同一个正则字面量在业务函数里再写一遍。
_RERUN_UNDEFINED_REFERENCES = re.compile(r"LaTeX Warning: There were undefined references\.")
RERUN_UNDEFINED_CITATION = re.compile(r"LaTeX Warning: Citation .* undefined")
RERUN_MULTIPLY_DEFINED_LABELS = re.compile(r"LaTeX Warning: There were multiply-defined labels\.")

# ── LaTeX log 中触发额外编译的警告模式 ──────────────────────────────
# 每条为 (包名, 正则)：
#   包名 = None  → 通用警告（LaTeX 核心引擎产生，任何项目都可能出现，始终检查）
#   包名 = str   → 包专属警告（仅当 log 中出现该包时才检查，避免无用扫描）
# 正则按警告出现频率排序，高频通用模式靠前可提前短路返回 True。
RERUN_LOG_PATTERNS: list[tuple[str | None, re.Pattern[str]]] = [
    # ── 通用模式（LaTeX 核心引擎，始终检查）─────────────────────────
    (None, _RERUN_UNDEFINED_REFERENCES),
    (None, re.compile(r"LaTeX Warning: Label\(s\) may have changed\. Rerun to get cross-references right\.")),
    (None, RERUN_UNDEFINED_CITATION),
    (None, RERUN_MULTIPLY_DEFINED_LABELS),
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
UNDEFINED_REF_PATTERN = re.compile(r"LaTeX Warning: (?:Reference|Citation) `([^']+)'")

#: 单类未定义键：签名差分继续用上面的合并正则（保持跨轮签名稳定），
#: 但**展示与计数**必须分开，否则文献键会被算进“未定义的交叉引用”。
UNDEFINED_REFERENCE_ONLY = re.compile(r"LaTeX Warning: Reference `([^']+)'")
UNDEFINED_CITATION_ONLY = re.compile(r"LaTeX Warning: Citation `([^']+)'")

# ── 永久性信号分类 ──────────────────────────────────────────────────────
# 只取决于源文件、再编译也消不掉的信号。它们只能靠改源码解决，绝不能拿来
# 当作"还需要再编一轮"的理由 —— 否则一个写错的 \cref 就能让收敛循环空转到
# 安全上限。这是省掉"确认轮"的关键依据（见 classify_signals）。
_PERMANENT_SIGNAL_PATTERNS = frozenset(
    {
        _RERUN_UNDEFINED_REFERENCES.pattern,
        RERUN_UNDEFINED_CITATION.pattern,
        RERUN_MULTIPLY_DEFINED_LABELS.pattern,
    }
)

#: 由上面的正则文本直接推导出的签名 token 集合（``pat{idx}`` 形式）。
#: 用推导而不是手写下标，避免 RERUN_LOG_PATTERNS 顺序调整时分类错位。
PERMANENT_PATTERN_TOKENS: frozenset[str] = frozenset(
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



def read_file_content(path: str | Path) -> str:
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


def stable_digest(content: str) -> bytes:
    """把辅助文件内容压成固定长度摘要，供 state_fingerprint 比较。

    直接拼接全文会让指纹长度随项目规模增长，且比较时仍需逐字节扫描；
    这里只取 SHA-256，既保证跨轮比较准确，也把指纹长度固定下来。
    """
    return hashlib.sha256(content.encode("utf-8", errors="replace")).digest()


def count_citations_content(aux_content: str) -> dict[str, int]:
    """统计一段 ``.aux`` 文本里各引用键的出现次数（纯函数，便于缓存复用）。

    BibTeX 会把同一次 ``\\cite`` 的多条键写成 ``\\citation{a,b}``；按逗号切开
    逐个计数，避免"合并写一行"和"分成多行"被当成不同的引用集合。
    """
    counter: dict[str, int] = defaultdict(int)
    for pattern in _CITE_PATTERNS:
        for match in pattern.finditer(aux_content):
            for key in match.group(1).split(","):
                name = key.strip()
                if name:
                    counter[name] += 1
    return counter


def _count_citations(file_name):
    """读取 ``.aux`` 文件并统计引用（保留旧接口：读文件 + 计数）。"""
    return count_citations_content(read_file_content(file_name))


_PACKAGE_MATCHER = re.compile(r"Package ([a-zA-Z][a-zA-Z0-9-]*)", re.IGNORECASE)


def extract_loaded_packages(log_content: str) -> set[str]:
    """从 LaTeX .log 中提取实际加载过的包名集合（小写归一化）。

    原理：LaTeX 在加载每个包时都会输出形如
      "Loading package glossaries on input line 42."
    的日志行，而包专属警告也以 "Package <名> Warning:" 开头。
    这里用宽松正则扫描所有出现过的包名片段，然后小写归一化做集合判断。
    """
    return {m.group(1).lower() for m in _PACKAGE_MATCHER.finditer(log_content)}


def normalize_aux_like(content: str) -> str:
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
