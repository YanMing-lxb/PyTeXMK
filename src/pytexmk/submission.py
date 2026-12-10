"""期刊投稿包生成与 pdflatex 兼容处理（3.9）。

期刊投稿系统通常只接受 **pdflatex**，而现代论文常用 XeLaTeX/LuaLaTeX +
fontspec/unicode-math/ctex，正文里还散落着 α、≤、→、°、µ、“”、— 等 Unicode
字符。直接把这些源文件丢给 pdflatex，会得到 ``Unicode character ... not set up
for use with LaTeX`` 之类的报错。

本模块做三件事：

1. **兼容性体检**：只扫描即将打包的 ``.tex``，报出 pdflatex 处理不了的字符
   与宏包及其 ``文件:行号``；**不自动改写正文**，由用户自己决定怎么改；
2. **导言区净化**：注释掉 fontspec/unicode-math/ctex 等只能 Xe/Lua 的宏包，
   补上 ``fontenc``/``inputenc``/``textcomp``；
3. **打包**：按 ``.fls`` 的 INPUT 记录收集真实依赖（图片、bib、bst、cls…），
   连同源 ``.bib`` 打成 zip；默认预设不附编译产物 ``.bbl``，``em`` 平铺包
   另收本轮 ``.bbl``/``.bst`` 等文献产物，并给出 PDF 页数/体积/编译轮数摘要。
"""

import hashlib
import json
import re
import shutil
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .base.exit import PyTeXMKError
from .base.i18n import set_language
from .core import indextools as det_indextools
from .core.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from .io.layout import (
    AUX_SUFFIXES,
    FLS_IGNORED_SUFFIXES,
    OUT_SUFFIXES,
    SUBMISSION_EXCLUDED_DIRS,
)
from .io.texfiles import graphics_path_items, iter_fls_inputs, mask_tex_noncode, matching_brace

_ = set_language("submission")

#: pdflatex 无法直接使用的宏包/机制（命中即需要在提交副本里处理）
PDFLATEX_INCOMPATIBLE = {
    "fontspec": _("pdflatex 不支持 fontspec（只能用 Xe/LuaLaTeX）；注释该宏包后字体回落到 Computer Modern"),
    "unicode-math": _("pdflatex 不支持 unicode-math；注释该宏包后数学符号需改成 ASCII 写法"),
    "ctex": _("ctex 依赖 xeCJK/fontspec，只能 XeLaTeX/LuaLaTeX 编译；中文正文无法用 pdflatex 处理"),
    "xeCJK": _("xeCJK 只能 XeLaTeX 编译；中文正文无法用 pdflatex 处理"),
    "luacode": _("luacode 只能 LuaLaTeX 编译；相关代码块需手工改写"),
    "luatexja": _("luatexja 只能 LuaLaTeX 编译；日文正文无法用 pdflatex 处理"),
    "polyglossia": _("polyglossia 需 XeLaTeX/LuaLaTeX；pdflatex 请用 babel"),
    "selnolig": _("selnolig 需 LuaLaTeX；已注释"),
    "microtype": "",  # 兼容，保留占位便于扩展
}

_PACKAGE_RE = re.compile(r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]*)\}")

#: 诊断日志里每个字符最多记录多少处 ``文件:行号``

_PACKAGE_LINE_RE = re.compile(
    r"^\s*\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]*)\}(?P<rest>.*)$"
)

#: 导言区里属于 Xe/Lua 专属字体设置的命令（整行注释）
_FONT_SETUP_REAL_PREFIXES = (
    "\\setmainfont",
    "\\setsansfont",
    "\\setmonofont",
    "\\setmathfont",
    "\\setCJKmainfont",
    "\\setCJKsansfont",
    "\\setCJKmonofont",
    "\\setCJKfamilyfont",
    "\\newfontfamily",
    "\\defaultfontfeatures",
    "\\xeCJKsetup",
    "\\ctexset",
)


@dataclass
class CompatReport:
    """pdflatex 兼容性体检结果：只报问题，不做任何改写。"""

    #: 非 ASCII 字符 → 出现次数（提交副本原样保留，需用户自己改成 ASCII 写法）
    non_ascii_chars: dict[str, int] = field(default_factory=dict)
    incompatible_packages: dict[str, str] = field(default_factory=dict)  # 宏包 → 原因
    tex_files: list[Path] = field(default_factory=list)
    #: 字符 → 前若干处 ``文件:行号``，写进诊断日志供排查
    char_locations: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.non_ascii_chars and not self.incompatible_packages


@dataclass
class EmEntry:
    """指南清单中的一个包内条目。"""

    flat: str
    rel: str
    kind: str
    em_type: str
    purpose: str
    order: int = 0
    #: 用途排序优先级：主稿 0 / 源码样式 1 / 表格 2 / 索引产物 3 / 插图 4
    purpose_rank: int = 1


@dataclass
class EmValidation:
    """候选 ZIP 本机编译验证结果。

    ``ok`` 只反映**阻断级**检查：编译进程错误、未生成 PDF、缺失文件。
    未定义交叉引用 / 文献引用属**告警级**，仅记录在 ``undefined_refs`` /
    ``undefined_citations``，不置 ``ok=False``，候选包照常发布。
    """

    ok: bool = True
    engine: str = ""
    engine_version: str = ""
    distribution: str = ""
    backends: list[str] = field(default_factory=list)
    pdf_pages: int | None = None
    undefined_refs: list[str] = field(default_factory=list)
    undefined_citations: list[str] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    error: str = ""
    #: 本次解包验证构建跑了几轮（读验证目录的共享状态；缺失为 None）
    rounds: int | None = None
    #: 逐轮 LaTeX 耗时（秒），顺序与编译轮次一致；无回调时为空
    round_times: list[float] = field(default_factory=list)
    #: 验证日志的诊断计数；日志不可用时 ``summary_available=False``
    summary_available: bool = True
    summary_errors: int = 0
    summary_warnings: int = 0
    summary_typesetting: int = 0
    #: 捕获的警告分组展开文本（面板在后处理段日志路径下方渲染）
    warning_block: str = ""


#: 默认预设包内随附的作者说明清单（README）；不计入面板“投稿文件数”。
SUBMISSION_NOTES_TXT = "pytexmk-submission-notes.txt"


def count_submission_files(files: Iterable[str]) -> int:
    """面板入包文件计数：包内说明 txt 是随附 README，不计入投稿文件数。"""
    return sum(1 for name in files if name != SUBMISSION_NOTES_TXT)


@dataclass
class PackResult:
    """投稿包生成结果。"""

    zip_path: Path
    files: list[str]
    compat: CompatReport
    pdf_pages: int | None = None
    pdf_bytes: int | None = None
    sha256: str = ""
    rounds: int | None = None
    #: 本次是否对导言区做净化（决定“不兼容宏包”算已处理还是需手改）
    sanitize: bool = False
    #: 导言区被注释/补丁的命令
    sanitized: list[str] = field(default_factory=list)
    #: 应存在的 ``.fls`` 路径（硬前置校验通过后写入）
    fls_path: Path | None = None
    #: 比 PDF 新的入包源文件（相对项目根）；空表示 PDF 不旧于源码
    stale_sources: list[str] = field(default_factory=list)
    #: 详细信息日志（与 zip 同目录，不进包）
    log_path: Path | None = None
    #: EM 上传指南（包外 Markdown，与 zip 同目录；默认包说明仍在包内）
    notes_path: Path | None = None
    # ── EM（Editorial Manager）平铺包专用 ──────────────────────────
    #: 打包预设：``default`` 或 ``em``
    preset: str = "default"
    #: EM 指南逐文件条目（dict：file/type/purpose/order）
    em_entries: list[dict] = field(default_factory=list)
    #: 候选 ZIP 本机编译验证结果；非 EM 模式为 None
    em_validation: EmValidation | None = None
    #: EM 验证是否通过；默认模式恒为 True
    em_ok: bool = True
    #: 打包/验证阶段的告警与未能自动解析的动态路径（文件:行号）
    warnings: list[str] = field(default_factory=list)


def _package_names(text: str) -> set[str]:
    """取出文档加载的所有宏包名（支持一行多个、``\\RequirePackage``）。

    调用方必须传入已经屏蔽注释/verbatim 的文本；``% \\usepackage{fontspec}``
    只是说明文字，不是真实依赖。
    """
    names: set[str] = set()
    for match in _PACKAGE_RE.finditer(text):
        for name in match.group(1).split(","):
            name = name.strip()
            if name:
                names.add(name)
    return names


def scan_compat(root: Path, sources: Iterable[Path]) -> CompatReport:
    """扫描**即将打包**的 ``.tex``：只报告 pdflatex 处理不了的内容，不改写任何字符。

    调用方（``build_pack``）传入实际 staged 的文件；没有“扫整个项目”的模式，
    否则没进包的稿件（如另一语种版本）会把无关字符算进告警。
    """
    root = Path(root)
    report = CompatReport()
    for tex in sources:
        if tex.suffix.lower() != ".tex" or not tex.is_file():
            continue
        report.tex_files.append(tex)
        try:
            text = tex.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            relative = tex.relative_to(root).as_posix()
        except ValueError:
            relative = tex.name
        # 注释里的 \usepackage 是说明，不是加载；verbatim/comment 里的内容也只是示例。
        masked = mask_tex_noncode(text)
        for name in _package_names(masked):
            if PDFLATEX_INCOMPATIBLE.get(name):
                report.incompatible_packages[name] = PDFLATEX_INCOMPATIBLE[name]
        for line_no, line in enumerate(masked.splitlines(), 1):
            for char in line:
                if ord(char) <= 127:
                    continue
                report.non_ascii_chars[char] = report.non_ascii_chars.get(char, 0) + 1
                slots = report.char_locations.setdefault(char, [])
                spot = f"{relative}:{line_no}"
                if not slots or slots[-1] != spot:
                    slots.append(spot)
    return report


def sanitize_preamble(text: str) -> tuple[str, list[str]]:
    """把导言区改成 pdflatex 能吃的版本。

    只处理导言区（``\\begin{document}`` 之前）：

    * 注释 fontspec / unicode-math / ctex / xeCJK / luacode / luatexja /
      polyglossia / selnolig（以及伴随的 ``\\setmainfont`` 等字体设置）；
    * 补 ``fontenc``/``inputenc``/``textcomp``（缺什么补什么）；
    * 一行加载多个宏包时，只摘掉不兼容的那个，保留同行的兼容宏包。
    """
    marker = "\\begin{document}"
    index = text.find(marker)
    if index < 0:
        return text, []
    preamble, body = text[:index], text[index:]
    notes: list[str] = []
    masked = mask_tex_noncode(text)
    masked_preamble, masked_body = masked[:index], masked[index:]

    def rewrite_line(line: str, masked: str) -> str:
        ending = line[len(line.rstrip("\r\n")):]
        stripped = line.lstrip()
        if stripped.startswith("%"):
            return line
        start = len(line) - len(stripped)
        if start < len(masked) and masked[start] != line[start]:
            # 行首命令落在被屏蔽的区块（verbatim/comment 环境）内，不是真实加载。
            return line
        match = _PACKAGE_LINE_RE.match(stripped)
        if match:
            names = [n.strip() for n in match.group(1).split(",") if n.strip()]
            bad = [n for n in names if PDFLATEX_INCOMPATIBLE.get(n)]
            if bad:
                good = [n for n in names if n not in bad]
                notes.extend(
                    _("注释不兼容宏包") + f" \\usepackage{{{name}}}" for name in bad
                )
                if good:
                    rest = match.group("rest").rstrip("\r\n")
                    return f"\\usepackage{{{','.join(good)}}}{rest}" + ending
                return f"% [pytexmk] {stripped.rstrip()}" + ending
            return line
        if any(stripped.startswith(prefix) for prefix in _FONT_SETUP_REAL_PREFIXES):
            notes.append(_("注释字体设置") + f" {stripped.split('{')[0].strip()}")
            return f"% [pytexmk] {stripped.rstrip()}" + ending
        return line

    line_pairs = zip(
        preamble.splitlines(keepends=True),
        masked_preamble.splitlines(keepends=True),
        strict=True,
    )
    preamble = "".join(rewrite_line(line, masked) for line, masked in line_pairs)

    # 「已存在」的判断只看真实加载/真实用法，注释里提到的宏包或命令不算。
    additions: list[str] = []
    if "fontenc" not in masked_preamble:
        additions.append("\\usepackage[T1]{fontenc}")
        notes.append(_("补 \\usepackage[T1]{fontenc}"))
    if "inputenc" not in masked_preamble:
        additions.append("\\usepackage[utf8]{inputenc}")
        notes.append(_("补 \\usepackage[utf8]{inputenc}"))
    if "textcomp" not in masked_preamble and any(
        cmd in masked_preamble + masked_body
        for cmd in (
            "\\textregistered", "\\texttrademark", "\\textperthousand",
            "\\texteuro", "\\textyen", "\\textdegree", "\\textmu", "\\textbullet",
        )
    ):
        additions.append("\\usepackage{textcomp}")
        notes.append(_("补 \\usepackage{textcomp}"))

    if additions:
        newline = "\r\n" if "\r\n" in text else "\n"
        block = (
            "% [pytexmk] pdflatex compatibility patch" + newline
            + newline.join(additions) + newline
        )
        doc = re.search(r"\\documentclass(?:\[[^\]]*\])?\{[^}]*\}", preamble)
        preamble = (
            preamble[: doc.end()] + newline + block + preamble[doc.end():]
            if doc
            else block + preamble
        )

    return preamble + body, notes


def _is_excluded_submission_path(relative: Path) -> bool:
    """投稿包收集时的目录排除规则（两种来源共用同一套语义）。"""
    return any(
        part.startswith(".") or part in SUBMISSION_EXCLUDED_DIRS
        for part in relative.parts[:-1]
    )


def _fls_files(root: Path, fls: Path) -> list[Path]:
    """从 .fls 的 INPUT 行收集依赖（只保留项目内、且非辅助产物）。"""
    files: list[Path] = []
    seen: set[str] = set()
    root_resolved = root.resolve()
    for raw in iter_fls_inputs(fls):
        path = Path(raw)
        if not path.is_absolute():
            # ``.fls`` 里的相对路径本来就相对 PWD（即项目根），不能依赖调用方的
            # 工作目录：从别处调用 CLI 时 CWD 不是项目根，会整批解析失败。
            path = root_resolved / path
        try:
            resolved = path.resolve()
            relative = resolved.relative_to(root_resolved)
        except OSError, ValueError:
            continue
        if _is_excluded_submission_path(relative):
            continue
        key = relative.as_posix()
        if key in seen or resolved.suffix.lower() in FLS_IGNORED_SUFFIXES:
            continue
        seen.add(key)
        if resolved.is_file():
            files.append(resolved)
    return files


class MissingFlsError(Exception):
    """缺少可读的 ``.fls`` 依赖清单：无法确定编译依赖，阻断打包。

    携带主文件与预期清单路径，供 CLI 失败面板点名“缺哪份清单 / 建议先编译”。
    """

    def __init__(self, message: str, *, main_file: Path, fls_path: Path):
        super().__init__(message)
        self.main_file = main_file
        self.fls_path = fls_path


def _require_fls(root: Path, auxdir: Path, build_name: str, main_source: Path) -> Path:
    """硬前置：当前主文件对应的 ``.fls`` 必须可读、非空且覆盖主文件。

    缺失 / 空白 / 项目内 INPUT 一条都匹配不上 / 清单未覆盖主文件时，
    抛 :class:`MissingFlsError`；不再回退到全目录后缀扫描（避免把未被当前
    主文件引用的另一稿件打进包里）。
    """
    aux_path = Path(auxdir)
    if not aux_path.is_absolute():
        aux_path = root / aux_path
    fls = aux_path / f"{build_name}.fls"
    reason: str | None = None
    if not fls.is_file():
        reason = _("未找到 .fls 依赖清单")
    elif fls.stat().st_size == 0:
        reason = _(".fls 依赖清单为空")
    else:
        candidates = _fls_files(root, fls)
        if not candidates:
            reason = _(".fls 中没有可识别的项目内 INPUT 记录")
        else:
            main_resolved = main_source.resolve()
            if not any(path.resolve() == main_resolved for path in candidates):
                reason = _(".fls 未覆盖当前主文件")
    if reason is not None:
        raise MissingFlsError(reason, main_file=main_source, fls_path=fls)
    return fls


#: PDF 摘要身份缓存：键为 ``(解析路径, mtime_ns, 大小)``，身份失效自动重算；
#: 只在单次进程内有效，不跨打包目录串味。
_pdf_summary_cache: dict[tuple[str, int, int], tuple[int | None, int | None]] = {}


def _pdf_summary(pdf: Path | None) -> tuple[int | None, int | None]:
    if pdf is None or not pdf.exists():
        return None, None
    try:
        stat = pdf.stat()
        identity = (str(pdf.resolve()), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None, None
    cached = _pdf_summary_cache.get(identity)
    if cached is not None:
        return cached
    size = stat.st_size
    pages: int | None = None
    try:
        from pypdf import PdfReader

        pages = len(PdfReader(str(pdf)).pages)
    except Exception:
        pages = None
    summary = (pages, size)
    _pdf_summary_cache[identity] = summary
    return summary



def _read_rounds(auxdir: Path) -> int | None:
    """从共享状态文件读上一次构建的轮数；缺失/损坏时返回 None。"""
    try:
        state = json.loads((auxdir / ".pytexmk_refcache.json").read_text(encoding="utf-8"))
        return (state.get("pytexmk") or {}).get("build", {}).get("round")
    except Exception:
        return None


def _stale_sources(pdf: Path, sources: Iterable[Path], root: Path) -> list[str]:
    """返回比 ``pdf`` 新的入包文件（相对项目根的 POSIX 路径）。

    范围覆盖入包的 ``.tex`` 源码、``.bib`` 文献与插图；材料比 PDF 新意味着
    用户核对过的 PDF 与包内材料不是同一版。留 1 秒容差，避免同一秒内编译
    写入的时间戳抖动造成误报。
    """
    try:
        pdf_mtime = pdf.stat().st_mtime
    except OSError:
        return []
    stale: list[str] = []
    for source in sources:
        try:
            if Path(source).stat().st_mtime > pdf_mtime + 1.0:
                stale.append(Path(source).relative_to(root).as_posix())
        except (OSError, ValueError):
            continue
    return sorted(set(stale))


def _infer_engine_from_log(log_path: Path | None) -> str | None:
    """从原始构建 ``.log`` 首段 banner 推断引擎；识别不出 / 无日志返回 ``None``。"""
    if log_path is None or not log_path.exists():
        return None
    try:
        head = "".join(
            log_path.read_text(encoding="utf-8", errors="replace").splitlines()[:20]
        )
    except OSError:
        return None
    match = _ENGINE_BANNER_RE.search(head)
    if not match:
        return None
    return _ENGINE_BANNER_CANON.get(match.group(1).lower())


def _engine_mismatch_warning(
    auxdir: Path, root: Path, project_name: str, engine: str | None
) -> str | None:
    """比对原始构建日志引擎与本次打包使用引擎；错配返回告警文案，一致/不可比对返回 ``None``。

    只告警不阻断：日志缺失或 banner 识别不出时不猜引擎；``engine`` 缺省（未指定）
    也不比对。
    """
    if not engine:
        return None
    inferred = _infer_engine_from_log(
        _locate_build_file(auxdir, root, f"{project_name}.log")
    )
    if inferred is None:
        return None
    from .core.project import standardize_name

    selected = standardize_name(engine)
    if selected == inferred:
        return None
    return (
        _("原始构建使用 %(log_engine)s，本次打包验证使用 %(engine)s，请确认引擎一致: ")
        % {"log_engine": inferred, "engine": selected}
    )


def _build_manifest(
    *,
    project_name: str,
    sanitize: bool,
    sanitized: list[str],
    compat: CompatReport,
) -> str:
    """生成包内 ``pytexmk-submission-notes.txt`` 的全文。"""
    lines = _manifest_header(project_name, sanitize)
    if sanitized:
        lines.extend(_sanitize_manifest_lines(sanitized))
    if not compat.ok:
        lines.extend(_compat_manifest_lines(compat, sanitize))
    lines.extend(_manifest_checklist())
    return "\n".join(lines) + "\n"


def _manifest_header(project_name: str, sanitize: bool) -> list[str]:
    """说明文件的表头。"""
    return [
        _("# PyTeXMK 投稿包说明"),
        f"# {_('项目')}: {project_name}",
        f"# {_('字符处理')}: {_('仅报告，未自动转换（正文保持原样）')}",
        f"# {_('导言区净化')}: {_('是') if sanitize else _('否')}",
        "",
    ]


def _sanitize_manifest_lines(sanitized: list[str]) -> list[str]:
    """导言区净化记录。"""
    return [_("## 导言区净化"), *(f"- {note}" for note in sanitized), ""]


def _compat_manifest_lines(compat: CompatReport, sanitize: bool) -> list[str]:
    """pdflatex 兼容性警告：非 ASCII 字符与不兼容宏包（包内不附逐处位置，位置在本地日志）。

    ``sanitize=True`` 时宏包已由导言区净化注释，只需说明、不需手改。
    """
    lines = [_("## pdflatex 兼容性警告")]
    if compat.non_ascii_chars:
        lines.append(_("- 以下非 ASCII 字符在提交副本里保持原样，pdflatex 无法处理，需手工改："))
        for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: -kv[1]):
            lines.append(f"- {_('非 ASCII 字符')} {char} (U+{ord(char):04X}) × {count}")
    if compat.incompatible_packages:
        if sanitize:
            lines.append(_("- 以下不兼容宏包已在提交副本中注释，无需手工处理："))
        else:
            lines.append(_("- 以下不兼容宏包仍留在提交副本里，pdflatex 无法编译，需手工处理："))
        for package, reason in compat.incompatible_packages.items():
            lines.append(f"- {_('不兼容宏包')} {package}: {reason}")
    lines.append("")
    return lines


def _manifest_checklist() -> list[str]:
    """提交前检查清单（默认打包；``em`` 平铺包另收本轮 ``.bbl``）。"""
    return [
        _("## 提交前检查清单"),
        _("- [ ] 在期刊系统允许的 pdflatex 版本上完整编译一次"),
        _("- [ ] 确认图片路径/文件名大小写与包内一致"),
        _("- [ ] 包内未附 .bbl：期刊端需运行 bibtex/biber 后重新编译参考文献"),
        _("- [ ] 检查版权/基金信息是否随投稿系统要求单独填写"),
        "",
    ]


def _compat_log_lines(compat: CompatReport, sanitize: bool) -> list[str]:
    """日志用的兼容性明细：宏包原因 + 每个字符的计数与出现位置。

    ``sanitize=True`` 时宏包已被净化注释，标注为“无需手改”，与正文字符分开写。
    """
    if not compat.incompatible_packages and not compat.non_ascii_chars:
        return []
    lines = [_("## pdflatex 兼容性（正文仅报告；导言区按需净化；注释已跳过）"), ""]
    if compat.incompatible_packages:
        state = _("提交副本已注释，无需手改") if sanitize else _("未自动处理，需手改")
        lines.append(
            _("### 不兼容宏包（%(n)s 个，%(state)s）")
            % {"n": len(compat.incompatible_packages), "state": state}
        )
        lines.extend(f"- {package}: {reason}" for package, reason in compat.incompatible_packages.items())
        lines.append("")
    if compat.non_ascii_chars:
        total = sum(compat.non_ascii_chars.values())
        lines.append(
            _("### 非 ASCII 字符（%(n)s 种，共 %(total)s 次）")
            % {"n": len(compat.non_ascii_chars), "total": total}
        )
        for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: (-kv[1], kv[0])):
            spots = compat.char_locations.get(char, [])
            where = f"：{', '.join(spots)}" if spots else ""
            lines.append(f"- {char} (U+{ord(char):04X}) × {count}{where}")
        lines.append("")
        lines.append(
            _(
                "说明：注释（行首/行尾）、verbatim/comment 环境、\\url/\\lstinline 参数里的"
                "字符不参与统计；条件块（\\iffalse）内的内容按正文统计。"
            )
        )
        lines.append("")
        lines.append(_("这些字符在提交副本里保持原样，需手工改成 ASCII 写法或删除；"))
        lines.append(_("中文/日文/俄文等非拉丁正文需要 ctex/xeCJK/babel 等方案，pdflatex 无法处理。"))
        lines.append("")
    return lines


def _diagnostic_log_text(result: PackResult) -> str:
    """汇总投稿包的全部诊断信息；终端只提示日志位置。"""
    try:
        zip_bytes = result.zip_path.stat().st_size
    except OSError:
        zip_bytes = 0
    lines = [
        _("# PyTeXMK 投稿包诊断日志"),
        f"{_('# 生成时间')}: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"{_('# 包文件')}: {result.zip_path}",
        f"{_('# 包内文件')}: {len(result.files)}",
        f"{_('# 体积')}: {zip_bytes} {_('字节')}（{zip_bytes / 1024 / 1024:.2f} MB）",
        f"{_('# PDF 页数')}: {result.pdf_pages if result.pdf_pages is not None else _('未知')}",
        f"{_('# 编译轮数')}: {result.rounds if result.rounds is not None else _('未知')}",
        f"# SHA-256: {result.sha256}",
        "",
        _("## 结论"),
    ]
    if result.compat.ok:
        lines.append(_("- 未发现 pdflatex 处理不了的非 ASCII 字符或不兼容宏包。"))
    else:
        if result.compat.incompatible_packages:
            count = len(result.compat.incompatible_packages)
            if result.sanitize:
                lines.append(
                    _("- 不兼容宏包 %(n)s 个，已在提交副本中注释，无需手工处理。")
                    % {"n": count}
                )
            else:
                lines.append(
                    _("- 不兼容宏包 %(n)s 个，仍留在提交副本里（keep_preamble 保留了导言区），需手工处理。")
                    % {"n": count}
                )
        if result.compat.non_ascii_chars:
            lines.append(
                _("- 非 ASCII 字符 %(n)s 种，共 %(total)s 次，提交副本未做转换。")
                % {
                    "n": len(result.compat.non_ascii_chars),
                    "total": sum(result.compat.non_ascii_chars.values()),
                }
            )
            lines.append(_("- 若期刊只接受 pdflatex：把这些字符改成 ASCII 写法或删除，再重新打包。"))
    lines.extend(["", _("## 产物检查")])
    where = result.fls_path.as_posix() if result.fls_path is not None else ".fls"
    lines.append(_("- 依赖清单来自 %(where)s。") % {"where": where})
    if result.pdf_bytes is None:
        lines.append(_("- 未找到构建 PDF，页数未知，无法判断源码与 PDF 是否同版。"))
    elif result.stale_sources:
        names = _("、").join(result.stale_sources[:3])
        more = _(" 等 %(n)s 个") % {"n": len(result.stale_sources)} if len(result.stale_sources) > 3 else ""
        lines.append(
            _("- PDF 早于 %(names)s%(more)s：建议重新编译后再提交。")
            % {"names": names, "more": more}
        )
    else:
        lines.append(_("- PDF 不旧于任何入包源文件。"))

    validation = getattr(result, "em_validation", None)
    if validation is not None:
        lines.extend(["", _("## 解包验证")])
        if validation.ok:
            lines.append(_("- 候选 ZIP 本机编译验证通过。"))
            if validation.engine:
                lines.append(
                    f"{_('- 引擎')}: {validation.engine} {validation.engine_version}"
                    f"（{validation.distribution}）"
                )
            if validation.pdf_pages is not None:
                lines.append(f"{_('- 验证 PDF 页数')}: {validation.pdf_pages}")
            if validation.rounds is not None:
                lines.append(f"{_('- 验证轮数')}: {validation.rounds}")
            for label, names in _validation_warning_items(validation):
                lines.append(f"- {label}: {', '.join(names)}")
        else:
            lines.append(_("- 候选 ZIP 本机编译验证未通过；已保留上次成功的 ZIP。"))
            if validation.error:
                lines.append(f"{_('- 错误')}: {validation.error}")
            if validation.undefined_refs:
                lines.append(f"{_('- 未定义交叉引用')}: {', '.join(validation.undefined_refs)}")
            if validation.undefined_citations:
                lines.append(f"{_('- 未定义文献引用')}: {', '.join(validation.undefined_citations)}")
            if validation.missing_files:
                lines.append(f"{_('- 缺失文件')}: {', '.join(validation.missing_files)}")

    lines.extend(["", _("## 包内文件"), *(f"- {name}" for name in result.files), ""])
    if result.sanitized:
        lines.extend(_sanitize_manifest_lines(result.sanitized))
    lines.extend(_compat_log_lines(result.compat, result.sanitize))
    lines.extend(_manifest_checklist())
    return "\n".join(lines) + "\n"


def _write_diagnostic_log(result: PackResult, path: Path) -> Path:
    """把诊断日志写到 ``<包名>.log``（与 zip 同目录，不进包）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_diagnostic_log_text(result), encoding="utf-8")
    return path


def _write_zip(staging: Path, staged: list[str], zip_path: Path, *, reproducible: bool) -> None:
    """把暂存目录打成 zip（先写 ``.zip.tmp`` 再原子替换）。

    ``reproducible=False`` 时使用源文件的修改时间。旧实现两个分支都落回
    ``ZipInfo`` 的默认 1980-01-01，开关等于没生效；现在关闭可复现才真的写入
    时间戳，开启时仍固定时间并按名称排序，保证同一内容两次打包哈希一致。
    """
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(set(staged)):
                info = zipfile.ZipInfo(name)
                if reproducible:
                    info.date_time = (1980, 1, 1, 0, 0, 0)  # 固定时间戳，便于复现
                else:
                    info.date_time = _zip_date_time(staging / name)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with zf.open(info, "w") as dest, (staging / name).open("rb") as src:
                    shutil.copyfileobj(src, dest)
        tmp_zip.replace(zip_path)
    finally:
        tmp_zip.unlink(missing_ok=True)


def _zip_date_time(path: Path) -> tuple[int, int, int, int, int, int]:
    """文件的本地修改时间 → ZIP 可接受的时间戳（1980–2107，偶数秒）。"""
    try:
        stamp = time.localtime(path.stat().st_mtime)[:6]
    except OSError:
        return (1980, 1, 1, 0, 0, 0)
    year, month, day, hour, minute, second = stamp
    if year < 1980:
        return (1980, 1, 1, 0, 0, 0)
    if year > 2107:
        return (2107, 12, 31, 23, 59, 58)
    # ZIP 的 DOS 时间字段只保存 2 秒精度；先截断，读回时才不会出现 1 秒偏差。
    return (year, month, day, hour, minute, second - second % 2)


@dataclass
class _SubmissionStager:
    """把候选文件写入 staging，并按配置净化导言区。

    字符一律原样复制：``-sp`` 只负责报告 pdflatex 处理不了的内容，
    不再自动改写正文。
    """

    root: Path
    staging: Path
    sanitize: bool
    staged: list[str] = field(default_factory=list)
    sanitized: list[str] = field(default_factory=list)

    def stage_candidate(self, source: Path) -> None:
        """按后缀处理一个 ``.fls``/fallback 候选；默认打包路径不收录编译产物 ``.bbl``。"""
        try:
            relative = source.relative_to(self.root)
        except ValueError:
            return
        suffix = source.suffix.lower()
        if suffix == ".bbl":
            return

        target = self.staging / relative
        if suffix == ".tex" and self.sanitize:
            self._stage_tex(source, target, relative.as_posix())
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.copy(target, preserve_metadata=True)
        self.staged.append(relative.as_posix())

    def _stage_tex(self, source: Path, target: Path, relative: str) -> None:
        """按需净化导言区；没有改动就按字节复制，避免 CRLF/编码被顺手改掉。"""
        text = source.read_text(encoding="utf-8", errors="replace")
        cleaned, notes = sanitize_preamble(text)
        if not notes:
            target.parent.mkdir(parents=True, exist_ok=True)
            source.copy(target, preserve_metadata=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(cleaned, encoding="utf-8")
        self.sanitized.extend(f"{relative}: {note}" for note in notes)

    def stage_bib(self, referenced: Iterable[Path], warnings: list[str]) -> None:
        """补入被当前主稿引用的 ``.bib``；未引用的数据库告警后排除出包。

        来源有二：``.fls`` 候选阶段已收的（按 ``staged`` 去重），以及静态扫描
        ``\\bibliography``/``\\addbibresource`` 解析出的库。既不在 ``.fls``、也未被
        正文引用的 ``.bib``（另一稿件或废弃库）不打入 ZIP，只在 ``warnings`` 点名。
        """
        seen = set(self.staged)
        referenced_resolved = {path.resolve() for path in referenced}
        for bib in sorted(self.root.rglob("*.bib")):
            try:
                relative = bib.relative_to(self.root)
            except ValueError:
                continue
            if _is_excluded_submission_path(relative):
                continue
            name = relative.as_posix()
            if name in seen:
                continue
            if bib.resolve() not in referenced_resolved:
                warnings.append(_("未被当前主稿引用，未打入投稿包: ") + name)
                continue
            target = self.staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            bib.copy(target, preserve_metadata=True)
            self.staged.append(name)
            seen.add(name)


def build_pack(
    root: str | Path,
    project_name: str,
    outdir: str | Path,
    auxdir: str | Path,
    *,
    pdf_name: str | None = None,
    submit_dir: str | Path = "./Submission",
    sanitize: bool = True,
    reproducible: bool = True,
    preset: str = "default",
    extra_files: list[str] | None = None,
    validator=None,
    engine: str | None = None,
    shell_escape: str | bool = "true",
    interaction: str | None = None,
    extra_args: list[str] | None = None,
    max_extra: int = 8,
    index: IndexOptions = DEFAULT_INDEX_OPTIONS,
    on_validation_start: Callable[[], None] | None = None,
    on_validation_round: Callable[[str, int, float], None] | None = None,
) -> PackResult:
    """生成投稿 zip：正文原样复制，只做导言区净化与兼容性报告。

    默认预设只带源 ``.bib``，不附编译产物 ``.bbl``；``preset="em"`` 走
    Editorial Manager 平铺包分支：所有条目落在 ZIP 根层级，收录本轮文献/索引
    产物（含 BibTeX/Biber 的 ``.bbl`` 与 ``.bst``），并生成逐文件标注 EM 类型
    与顺序的上传指南。两种预设都把候选 ZIP 解包到临时目录用本机引擎编译验证一次。
    验证分两级：阻断级（编译进程错误、未生成 PDF、缺失文件）保留上次成功的
    ZIP，不覆盖发布目录；告警级（未定义交叉引用、文献引用）照常发布，仅在面板
    与诊断日志中黄色提示。
    """
    if str(preset).lower() == EM_PRESET:
        return build_pack_em(
            root,
            project_name,
            outdir,
            auxdir,
            pdf_name=pdf_name,
            submit_dir=submit_dir,
            reproducible=reproducible,
            extra_files=extra_files,
            validator=validator,
            engine=engine,
            shell_escape=shell_escape,
            interaction=interaction,
            extra_args=extra_args,
            max_extra=max_extra,
            index=index,
            on_validation_start=on_validation_start,
            on_validation_round=on_validation_round,
        )

    root = Path(root).resolve()
    outdir = Path(outdir)
    auxdir = Path(auxdir)
    # build_name 是 TeX 的 jobname（--jobname 后的输出名）；源 .tex 仍按 project_name。
    build_name = pdf_name or project_name
    staging_parent = Path(tempfile.mkdtemp(prefix="pytexmk_submission_"))
    staging = staging_parent / project_name
    staging.mkdir(parents=True)

    main_source = root / f"{project_name}.tex"
    if not main_source.exists():
        raise FileNotFoundError(_("主文件不存在，无法生成投稿包: ") + str(main_source))
    # .fls 是硬前置：缺失 / 空白 / 不覆盖主文件即阻断，不再按后缀兜底扫全项目。
    fls = _require_fls(root, auxdir, build_name, main_source)
    candidates = _fls_files(root, fls)

    stager = _SubmissionStager(root=root, staging=staging, sanitize=sanitize)

    try:
        for source in sorted(set(candidates)):
            stager.stage_candidate(source)
        # 投稿系统要求包内存在可编译的主入口：.fls 漏记主文件（或候选被过滤器
        # 排除）时，必须显式补进 <project_name>.tex，否则包里有 PDF 没有入口。
        # zip 内的名字统一用 POSIX 分隔符；Windows 的 `project_name` 可能带 `\`。
        main_entry = Path(f"{project_name}.tex").as_posix()
        if main_entry not in {Path(name).as_posix() for name in stager.staged}:
            stager.stage_candidate(main_source)

        # 体检与文献静态扫描都以已入包 .tex 为种子；章节文件由扫描递归展开。
        packed_tex = sorted(
            root / Path(name) for name in stager.staged if name.lower().endswith(".tex")
        )
        static_extra, _static_index = _em_scan_static(root, packed_tex)
        referenced_bibs = {
            path
            for path in list(candidates) + static_extra
            if path.suffix.lower() == ".bib"
        }
        bib_warnings: list[str] = []
        stager.stage_bib(referenced_bibs, bib_warnings)
        engine_warning = _engine_mismatch_warning(auxdir, root, project_name, engine)
        if engine_warning:
            bib_warnings.append(engine_warning)

        # 只体检真正进包的 .tex：没被这次编译引用、也没打进去的稿件（如另一语种
        # 版本）不该出现在报告里，否则告警数量会被无关文件稀释。
        compat = scan_compat(root, packed_tex)

        manifest = _build_manifest(
            project_name=project_name,
            sanitize=sanitize,
            sanitized=stager.sanitized,
            compat=compat,
        )
        (staging / SUBMISSION_NOTES_TXT).write_text(manifest, encoding="utf-8")
        stager.staged.append(SUBMISSION_NOTES_TXT)

        pdf_path = outdir / f"{build_name}.pdf"
        pages, pdf_bytes = _pdf_summary(pdf_path)
        # 入包源码/文献/图像比 PDF 新 → 用户核对的 PDF 与包内材料不是同一版。
        packed_files = [
            root / Path(name)
            for name in stager.staged
            if name != SUBMISSION_NOTES_TXT
        ]
        stale = _stale_sources(pdf_path, packed_files, root)

        submit = Path(submit_dir)
        if not submit.is_absolute():
            submit = root / submit
        submit.mkdir(parents=True, exist_ok=True)
        zip_path = submit / f"{project_name}-submission.zip"
        previous_zip = zip_path if zip_path.exists() else None

        # 先写临时候选包，解包验证通过后才覆盖发布目录；失败保留上次成功包。
        candidate_zip = staging_parent / "candidate.zip"
        _write_zip(staging, stager.staged, candidate_zip, reproducible=reproducible)
        validation = _run_validation(
            validator,
            candidate_zip,
            staging_parent,
            project_name,
            engine or "XeLaTeX",
            shell_escape=shell_escape,
            interaction=interaction,
            extra_args=extra_args,
            max_extra=max_extra,
            index=index,
            on_validation_start=on_validation_start,
            on_validation_round=on_validation_round,
        )

        if not validation.ok:
            result = PackResult(
                zip_path=previous_zip if previous_zip is not None else zip_path,
                files=sorted(set(stager.staged)),
                compat=compat,
                preset="default",
                em_validation=validation,
                em_ok=False,
                warnings=bib_warnings,
            )
            result.log_path = submit / f"{project_name}-submission.log"
            result.log_path.write_text(_diagnostic_log_text(result), encoding="utf-8")
            return result

        _write_zip(staging, stager.staged, zip_path, reproducible=reproducible)
        with zip_path.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        rounds = _read_rounds(auxdir)
        try:
            fls_display: Path = fls.resolve().relative_to(root)
        except (OSError, ValueError):
            fls_display = fls

        result = PackResult(
            zip_path=zip_path,
            files=sorted(set(stager.staged)),
            compat=compat,
            pdf_pages=pages,
            pdf_bytes=pdf_bytes,
            sha256=digest,
            rounds=rounds,
            sanitize=sanitize,
            sanitized=stager.sanitized,
            fls_path=fls_display,
            stale_sources=stale,
            em_validation=validation,
            em_ok=True,
            warnings=bib_warnings
            + [
                f"{label}: {', '.join(names)}"
                for label, names in _validation_warning_items(validation)
            ],
        )
        # 与 zip 同目录的 <包名>.log：终端只提示路径，明细全部落盘。
        result.log_path = _write_diagnostic_log(result, zip_path.with_suffix(".log"))
        return result
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


# ════════════════════════════════════════════════════════════════════════
# Editorial Manager（EM）平铺投稿包
# ════════════════════════════════════════════════════════════════════════

EM_PRESET = "em"

#: 图像后缀（EM 类型 Figure；作为插图的 PDF 也在此列）
EM_FIGURE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".eps", ".pdf", ".svg", ".tif", ".tiff", ".gif"}
)
#: 指南里默认归为 Manuscript 的源码 / 样式 / 索引产物后缀
EM_MANUSCRIPT_SUFFIXES = frozenset(
    {
        ".tex", ".bib", ".bbl", ".bst", ".cls", ".clo", ".sty", ".cfg", ".def",
        ".bbx", ".cbx", ".lbx", ".ist", ".xdy", ".nlo", ".nls", ".ilg", ".idx",
        ".ind", ".glo", ".gls", ".glg", ".alg", ".acn", ".acr", ".glstex",
    }
)
EM_KNOWN_SUFFIXES = EM_FIGURE_SUFFIXES | EM_MANUSCRIPT_SUFFIXES

_INVALID_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"COM{i}" for i in range(1, 10)
} | {f"LPT{i}" for i in range(1, 10)}


def _invalid_flat_name(name: str) -> str | None:
    """返回非法平铺文件名的原因；合法返回 ``None``。

    两类硬阻断：EM/系统不接受的字符（``\\ / : * ? " < > |`` 与控制符），
    以及 Windows 保留名（CON/PRN/AUX/NUL/COMx/LPTx，按去后缀主名大写比对）。
    这两类不落盘、也不自动清洗改名，必须由作者改文件名后重新打包。
    """
    if _INVALID_NAME_CHARS.search(name):
        return _("含 EM/系统不接受的字符")
    if Path(name).stem.upper() in _WINDOWS_RESERVED:
        return _("系统保留名")
    return None

#: 静态引用命令：input/include 章节，includegraphics 插图，bibliography/addbibresource
#: 文献，bibliographystyle 样式
_REF_COMMAND_RE = re.compile(
    r"\\(?P<cmd>input|include|includegraphics|bibliography|addbibresource|bibliographystyle)\*?"
    r"(?:\[[^\]]*\])?\{(?P<arg>[^}]*)\}"
)
#: ``\graphicspath{{dir/}{dir2/}}``：插图搜索前缀（相对当前 .tex 所在目录）。
#: 命令只做定位，参数体交给 ``matching_brace`` 按花括号深度配对，避免 ``[^}]*``
#: 在第一个内层目录的收尾 ``}`` 处截断，丢掉第二个及以后的搜索目录。
_GRAPHICSPATH_CMD_RE = re.compile(r"\\graphicspath(?![A-Za-z])\s*")
#: 含宏变量/参数/插值的 token 无法在打包期静态解析
_DYNAMIC_TOKEN_RE = re.compile(r"[\\#$]")

#: 省略扩展名时按命令类型尝试补全的后缀
_CMD_SUFFIXES: dict[str, tuple[str, ...]] = {
    "input": (".tex",),
    "include": (".tex",),
    "includegraphics": (".png", ".jpg", ".jpeg", ".eps", ".pdf", ".svg", ".tif", ".tiff", ".gif"),
    "bibliography": (".bib",),
    "addbibresource": (".bib",),
    "bibliographystyle": (".bst",),
}

#: EM 官方指南明确列举的类型；其余索引/术语表产物归入“需核对”
_EM_OFFICIAL_SUFFIXES = EM_FIGURE_SUFFIXES | {
    ".tex", ".bib", ".bbl", ".bst", ".cls", ".clo", ".sty", ".cfg", ".def",
    ".bbx", ".cbx", ".lbx", ".nlo", ".nls", ".ilg",
}

_MISSING_FILE_RE = re.compile(r"! LaTeX Error: File `([^']+)' not found")
_NO_FILE_RE = re.compile(r"No file ([^\s.]+\.\w+)\.")
_MIKTEX_MARKERS = ("initexmf", "miktex-pdflatex", "miktex-xetex", "miktex-lualatex")

#: 原始构建 .log 首段 banner：``This is XeTeX/pdfTeX/LuaTeX, Version ...``
_ENGINE_BANNER_RE = re.compile(r"This is\s+(XeTeX|pdfTeX|LuaTeX)\b", re.IGNORECASE)
_ENGINE_BANNER_CANON = {
    "xetex": "XeLaTeX",
    "pdftex": "PdfLaTeX",
    "luatex": "LuaLaTeX",
}


class EmPackError(Exception):
    """EM 打包阻断：冲突 / 非法名 / 动态路径无法解析 / 必备产物缺失。"""

    def __init__(self, message: str, *, task: str = "", missing: list[str] | None = None):
        super().__init__(message)
        self.task = task
        self.missing = missing or []


def _rel_posix(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


def _em_dedupe(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for path in paths:
        key = path.resolve()
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def _em_candidates(root: Path, fls: Path, extra_files: list[str] | None) -> list[Path]:
    """按已校验过的 ``.fls`` 收集 EM 候选；``.fls`` 硬前置在调用方完成。"""
    return _em_merge_extra(root, _fls_files(root, fls), extra_files)


def _em_merge_extra(root: Path, candidates: list[Path], extra_files: list[str] | None) -> list[Path]:
    merged = list(candidates)
    seen = {p.resolve() for p in merged}
    for raw in extra_files or []:
        candidate = (root / raw).resolve()
        if candidate.is_file() and candidate not in seen:
            seen.add(candidate)
            merged.append(candidate)
    return merged


def _graphics_prefixes(tex_dir: Path, text: str) -> list[Path]:
    """解析 ``\\graphicspath`` 声明的插图前缀；返回当前目录在前、项目根兜底。"""
    prefixes: list[Path] = [tex_dir]
    masked = mask_tex_noncode(text)
    for match in _GRAPHICSPATH_CMD_RE.finditer(masked):
        index = match.end()
        if index < len(masked) and masked[index] == "[":
            close = masked.find("]", index + 1)
            index = len(masked) if close < 0 else close + 1
        if index >= len(masked) or masked[index] != "{":
            continue
        end = matching_brace(masked, index)
        if end < 0:
            continue
        for chunk in graphics_path_items(masked[index + 1 : end]):
            if chunk and not _DYNAMIC_TOKEN_RE.search(chunk):
                prefixes.append((tex_dir / chunk).resolve())
    return prefixes


def _resolve_ref_token(
    root: Path, tex_dir: Path, prefixes: list[Path], token: str, cmd: str
) -> Path | None:
    """按命令类型在各前缀目录与项目根下解析引用，省略扩展名时补全候选后缀。"""
    suffixes = _CMD_SUFFIXES.get(cmd, ())
    bases: list[Path] = [base / token for base in prefixes]
    bases.append(root / token)
    if suffixes:
        for base in list(bases):
            for suffix in suffixes:
                if not base.name.lower().endswith(suffix):
                    bases.append(base.with_name(base.name + suffix))
    for candidate in bases:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _em_scan_static(
    root: Path, seed_tex: list[Path]
) -> tuple[list[Path], dict[Path, str]]:
    """递归扫描 .tex 静态引用（章节/插图/文献/样式），补齐 .fls 漏记的依赖。

    返回 ``(新增文件, resolved → rel 索引)``；索引同时供收集与改写复用，避免
    两边各跑一遍解析导致结果漂移。章节文件入队继续展开，直到没有新文件。
    """
    seen: dict[Path, str] = {}
    queue = list(seed_tex)
    extra: list[Path] = []
    while queue:
        tex = queue.pop(0)
        try:
            text = tex.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        masked = mask_tex_noncode(text)
        prefixes = _graphics_prefixes(tex.parent, text)
        for match in _REF_COMMAND_RE.finditer(masked):
            cmd = match.group("cmd")
            for token in match.group("arg").split(","):
                token = token.strip()
                if not token or _DYNAMIC_TOKEN_RE.search(token):
                    continue
                resolved = _resolve_ref_token(root, tex.parent, prefixes, token, cmd)
                if resolved is None:
                    continue
                if resolved not in seen:
                    seen[resolved] = _rel_posix(root, resolved)
                    extra.append(resolved)
                    if resolved.suffix.lower() == ".tex":
                        queue.append(resolved)
    return extra, seen


def _em_flatten(
    root: Path, sources: list[Path]
) -> tuple[dict[Path, str], list[str]]:
    """把项目内路径映射成 ZIP 根层级的平铺文件名；返回映射与告警。

    同名 / 大小写重名先用父目录主干前缀消歧，再加祖父目录；终检仍冲突则
    抛 ``EmPackError`` 阻断，避免暂存时后写覆盖先写。
    """
    rels: list[tuple[Path, Path]] = []
    warnings: list[str] = []
    for source in sources:
        try:
            rel = source.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            warnings.append(_("文件不在项目目录内，已跳过: ") + str(source))
            continue
        rels.append((source.resolve(), rel))

    flat: dict[Path, str] = {resolved: rel.name for resolved, rel in rels}

    # 同名 / 大小写冲突：父目录前缀消歧；仍冲突再加一级父目录主干。
    for group in _lower_groups(flat).values():
        if len(group) <= 1:
            continue
        for resolved in group:
            rel = next(r for s, r in rels if s == resolved)
            if rel.parent == Path("."):
                continue
            prefix = rel.parent.stem
            candidate = f"{prefix}-{rel.name}"
            existing = {name.lower() for name in flat.values()}
            if candidate.lower() in existing:
                grand = rel.parent.parent.stem
                candidate = f"{grand}-{prefix}-{rel.name}"
            flat[resolved] = candidate

    # 终检：仍存在大小写不敏感重名 → 阻断，防止暂存覆盖。
    collisions: list[str] = []
    for names in _lower_groups(flat).values():
        if len(names) > 1:
            rels_of = [next(r for s, r in rels if s == resolved).as_posix() for resolved in names]
            collisions.append(" / ".join(rels_of))
    if collisions:
        raise EmPackError(_("平铺文件名冲突，无法自动消歧"), missing=collisions)

    blocked: list[str] = []
    for resolved, name in flat.items():
        rel = next(r for s, r in rels if s == resolved)
        reason = _invalid_flat_name(name)
        if reason is not None:
            blocked.append(f"{rel.as_posix()} → {name}（{reason}）")
            continue
        if Path(name).suffix.lower() not in EM_KNOWN_SUFFIXES:
            warnings.append(
                _("扩展名 %(s)s 不在 EM 常用清单内，上传前请核对期刊是否允许: ")
                % {"s": Path(name).suffix} + rel.as_posix()
            )
    if blocked:
        # 非法字符 / 保留名落盘前阻断：不自动清洗改名，由作者改文件名后重新打包。
        raise EmPackError(
            _("文件名非法或为系统保留名，未自动改名"), missing=blocked
        )
    return flat, warnings


def _lower_groups(flat: dict[Path, str]) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = {}
    for resolved, name in flat.items():
        groups.setdefault(name.lower(), []).append(resolved)
    return groups


def _em_rewrite_tex(
    text: str,
    rel: Path,
    flat_by_rel: dict[str, str],
    root: Path,
    issues: list[str],
    ref_index: dict[Path, str],
) -> str:
    """把提交副本里的静态路径改写成平铺后的根层级文件名。

    匹配在等长掩码（注释/verbatim 已屏蔽）上进行，再按跨度回填到原文，
    保证注释与代码区里的同名命令不被误改。路径解析与收集共用同一套结果。
    """
    tex_dir = root / rel.parent
    masked = mask_tex_noncode(text)
    matches = list(_REF_COMMAND_RE.finditer(masked))
    if not matches:
        return text
    prefixes = _graphics_prefixes(tex_dir, text)

    pieces: list[str] = []
    cursor = 0
    for match in matches:
        cmd = match.group("cmd")
        line_no = text.count("\n", 0, match.start()) + 1
        new_parts: list[str] = []
        for token in match.group("arg").split(","):
            stripped = token.strip()
            if not stripped:
                new_parts.append(token)
                continue
            if _DYNAMIC_TOKEN_RE.search(stripped):
                issues.append(
                    f"{rel.as_posix()}:{line_no} "
                    + _("动态路径无法自动解析: ") + stripped + " "
                    + _("（需手工映射到平铺后的文件名）")
                )
                new_parts.append(token)
                continue
            resolved = _resolve_ref_token(root, tex_dir, prefixes, stripped, cmd)
            if resolved is not None:
                rel_key = ref_index.get(resolved) or _rel_posix(root, resolved)
                if rel_key in flat_by_rel:
                    new_parts.append(flat_by_rel[rel_key])
                    continue
            new_parts.append(token)
        old = match.group(0)
        new = old.replace(match.group("arg"), ", ".join(new_parts))
        pieces.append(text[cursor:match.start()])
        pieces.append(new)
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces)


def _locate_build_file(auxdir: Path, root: Path, name: str) -> Path | None:
    for base in (auxdir, root):
        candidate = base / name
        if candidate.is_file():
            return candidate.resolve()
    return None


def _resolve_data_file(root: Path, auxdir: Path, name: str, suffix: str) -> Path | None:
    for candidate in (root / f"{name}{suffix}", root / name, auxdir / f"{name}{suffix}", auxdir / name):
        if candidate.is_file():
            return candidate.resolve()
    return None


@dataclass
class _EmBackends:
    """从本轮构建产物里判出的文献 / 术语表后端（规则对齐 detection 检测）。"""

    bib_engine: str | None = None
    bib_names: list[str] = field(default_factory=list)
    bib2gls: bool = False
    embedded: bool = False


def _em_detect_backends(aux_content: str, bcf_content: str) -> _EmBackends:
    """复用 detection 的模式判定后端；外部后端优先于内嵌 ``\\bibcite``。

    收敛后的 BibTeX ``.aux`` 同时含 ``\\bibdata`` 与 ``\\bibcite``：若先按
    ``\\bibcite`` 判成内嵌文献表，就会漏收 ``.bbl``。bib2gls 与文献引擎解耦，
    必须独立识别，纯术语表文档也能命中。
    """
    from .core import detector as det

    info = _EmBackends()
    info.bib2gls = bool(
        det.BIB2GLS_AUX_PATTERN.search(aux_content)
        or (bcf_content and det.BIB2GLS_BCF_PATTERN.search(bcf_content))
    )
    if det.BIBER_PATTERN.search(aux_content) and bcf_content:
        datasources = [x.strip() for x in det.BIBER_BIB_PATTERN.findall(bcf_content) if x.strip()]
        if datasources:
            info.bib_engine = "biber"
            info.bib_names = datasources
    elif det.BIBTEX_PATTERN.search(aux_content):
        info.bib_engine = "bibtex"
        bib_match = det.BIBTEX_BIB_PATTERN.search(aux_content)
        if bib_match:
            info.bib_names = [x.strip() for x in bib_match.group(1).split(",") if x.strip()]
    info.embedded = info.bib_engine is None and bool(re.search(r"\\bibcite", aux_content))
    return info


def _em_collect_artifacts(
    build_root: Path, auxdir: Path, jobname: str, info: _EmBackends
) -> tuple[list[Path], list[str], list[str], list[str]]:
    """收集**本轮构建**生成的文献 / 索引产物。

    只扫传入的 auxdir（平铺暂存稿本轮产物），不回读旧工程 Auxiliary，避免把
    过期的 ``.nls`` / ``.ind`` 或无关命名索引带入包内。返回
    ``(产物, 后端名, 必备缺失, 可选缺失)``。
    """
    from .core import detector as det

    artifacts: list[Path] = []
    backends: list[str] = []
    fatal: list[str] = []
    optional: list[str] = []

    aux_path = _locate_build_file(auxdir, build_root, f"{jobname}.aux")
    aux_content = det._read_file_content(aux_path) if aux_path and aux_path.exists() else ""
    bcf_path = _locate_build_file(auxdir, build_root, f"{jobname}.bcf")
    bcf_content = det._read_file_content(bcf_path) if bcf_path and bcf_path.exists() else ""
    log_path = _locate_build_file(auxdir, build_root, f"{jobname}.log")
    log_content = det._read_file_content(log_path) if log_path and log_path.exists() else ""

    # ── 文献：BibTeX / Biber；内嵌 thebibliography 无需 .bbl ──
    if info.bib_engine:
        backends.append(info.bib_engine)
        bbl = _locate_build_file(auxdir, build_root, f"{jobname}.bbl")
        if bbl is None:
            fatal.append(f"{jobname}.bbl")
        else:
            artifacts.append(bbl)

        for name in info.bib_names:
            bib = _resolve_data_file(build_root, auxdir, name, ".bib")
            if bib is not None:
                artifacts.append(bib)
            else:
                fatal.append(f"{name}.bib")

        if info.bib_engine == "bibtex":
            for style in det.BIBTEX_STYLE_PATTERN.findall(aux_content):
                bst = _resolve_data_file(build_root, auxdir, style.strip(), ".bst")
                if bst is not None:
                    artifacts.append(bst)
    elif info.embedded:
        backends.append(_("thebibliography（内嵌文献表，无需 .bbl）"))

    # ── bib2gls：独立于文献引擎；.glstex 与其术语资源一并携带 ──
    if info.bib2gls:
        backends.append("bib2gls")
        for base in (auxdir, build_root):
            if base.is_dir():
                artifacts.extend(p.resolve() for p in base.glob("*.glstex"))
        for name in [x.strip() for x in det.BIBER_BIB_PATTERN.findall(bcf_content) if x.strip()]:
            bib = _resolve_data_file(build_root, auxdir, name, ".bib")
            if bib is not None:
                artifacts.append(bib)

    # ── nomencl：.nlo / .nls / .ilg 三件套，缺一即阻断 ──
    nlo = _locate_build_file(auxdir, build_root, f"{jobname}.nlo")
    if nlo is not None:
        backends.append("nomencl")
        artifacts.append(nlo)
        for ext in (".nls", ".ilg"):
            produced = _locate_build_file(auxdir, build_root, f"{jobname}{ext}")
            if produced is not None:
                artifacts.append(produced)
            else:
                fatal.append(f"{jobname}{ext}")

    # ── makeidx / imakeidx：各命名索引的 .idx / .ind（必备）/ .ilg（可选）──
    # 只扫本轮构建目录（auxdir 与暂存根），避免把旧目录里同名的 .idx 误收进包。
    idx_stems: set[str] = set()
    for base in (auxdir, build_root):
        if base.is_dir():
            idx_stems.update(path.stem for path in base.glob("*.idx") if path.is_file())
    idx_stems = sorted(idx_stems)
    named = [stem for stem in idx_stems if stem != jobname]
    if idx_stems:
        backends.append("makeidx" if not named else f"makeidx ({', '.join(named)})")
    for stem in idx_stems:
        for ext, optional_flag in ((".idx", False), (".ind", False), (".ilg", True)):
            produced = _locate_build_file(auxdir, build_root, f"{stem}{ext}")
            if produced is not None:
                artifacts.append(produced)
            elif optional_flag:
                optional.append(f"{stem}{ext}")
            else:
                fatal.append(f"{stem}{ext}")

    # ── glossaries / glossaries-extra（bib2gls 分支已在文献段处理）──
    if not info.bib2gls:
        specs = det_indextools.glossaries_discover(jobname, aux_content, log_content, auxdir)
        if specs:
            backends.append("glossaries")
        for spec in specs:
            for ext, optional_flag in (
                (spec.ext_in, False),
                (spec.ext_out, False),
                (spec.ctx.get("glg", ""), True),
            ):
                if not ext:
                    continue
                produced = _locate_build_file(auxdir, build_root, f"{jobname}.{ext}")
                if produced is not None:
                    artifacts.append(produced)
                elif optional_flag:
                    optional.append(f"{jobname}.{ext}")
                else:
                    fatal.append(f"{jobname}.{ext}")

    return _em_dedupe(artifacts), backends, fatal, optional


#: 官方指南未列举、需在指南中提示核对的索引/术语表产物后缀
_EM_INDEX_ARTIFACT_SUFFIXES = {
    ".idx", ".ind", ".glo", ".gls", ".glg",
    ".alg", ".acn", ".acr", ".glstex",
}

#: Aries / Elsevier 指南明确列举的符号表三件套（归官方 Manuscript）
_EM_OFFICIAL_INDEX_SUFFIXES = {".nlo", ".nls", ".ilg"}


def _em_classify(flat: str, is_main: bool) -> tuple[str, str, str, int]:
    suffix = Path(flat).suffix.lower()
    if suffix in EM_FIGURE_SUFFIXES:
        em_type = "Figure"
    else:
        em_type = "Manuscript"

    if is_main:
        purpose = _("主稿（Manuscript 入口）")
        rank = 0
    elif suffix == ".tex":
        purpose = _("章节/独立源文件")
        rank = 1
    elif suffix == ".bib":
        purpose = _("参考文献数据库")
        rank = 1
    elif suffix == ".bbl":
        purpose = _("本次编译生成的参考文献表")
        rank = 1
    elif suffix in {".bst", ".cls", ".clo", ".sty", ".cfg", ".def", ".bbx", ".cbx", ".lbx"}:
        purpose = _("样式或宏包文件")
        rank = 1
    elif suffix in _EM_OFFICIAL_INDEX_SUFFIXES:
        purpose = _("符号表/索引产物（官方指南列举）")
        rank = 2
    elif suffix in _EM_INDEX_ARTIFACT_SUFFIXES:
        purpose = _("索引/术语表产物（官方指南未列举，需核对）")
        rank = 3
    elif em_type == "Figure":
        purpose = _("插图")
        rank = 4
    else:
        purpose = _("随包资源")
        rank = 1

    kind = "figure" if em_type == "Figure" else "source"
    return kind, em_type, purpose, rank


def _em_order_entries(entries: list[EmEntry], project_name: str) -> list[EmEntry]:
    def rank(entry: EmEntry) -> tuple[int, str]:
        return (entry.purpose_rank, entry.flat)

    ordered = sorted(entries, key=rank)
    for index, entry in enumerate(ordered, 1):
        entry.order = index
    return ordered


def _build_em_guide(
    entries: list[EmEntry],
    *,
    project_name: str,
    backends: list[str],
    validation: EmValidation | None,
) -> str:
    lines = [
        _("# PyTeXMK · Editorial Manager 上传指南"),
        f"# {_('项目')}: {project_name}",
    ]
    if validation is not None:
        verdict = _("通过") if validation.ok else _("未通过")
        lines.append(f"# {_('本机编译验证')}: {verdict}")
        if backends:
            lines.append(f"# {_('运行后端')}: {', '.join(backends)}")
    lines.append("")

    lines.append(_("## 逐文件上传清单（主稿最先，图像最后）"))
    lines.append(_("顺序 | EM 类型 | 文件 | 用途"))
    lines.append("|---|---|---|---|")
    for entry in entries:
        lines.append(f"{entry.order} | {entry.em_type} | {entry.flat} | {entry.purpose}")
    lines.append("")

    review = [
        e.flat for e in entries if Path(e.flat).suffix.lower() not in _EM_OFFICIAL_SUFFIXES
    ]
    if review:
        lines.append(_("## 需核对的文件"))
        lines.append(
            _(
                "- 以下格式未在 EM 官方 LaTeX 指南中列举（含索引/术语表产物），建议先按 Manuscript 归类，"
                "并核对期刊是否允许上传:"
            )
        )
        for name in review:
            lines.append(f"  - {name}")
        lines.append("")

    lines.extend(
        [
            _("## 上传说明"),
            _("- .tex 源文件（主稿与章节）属于 LaTeX source files，按 Manuscript 上传，不要归为 Supplemental。"),
            _("- 插图（含作为插图的 PDF）按 Figure 上传；其余源码、文献与样式文件按 Manuscript 上传。"),
            "",
            _("## 上传方式 A：期刊允许单独提交稿件 PDF"),
            _("1. 使用你自己核对过的 PDF 作为 Manuscript 上传。"),
            _("2. 按期刊要求上传本 ZIP 中的源文件归档。"),
            "",
            _("## 上传方式 B：由 EM 编译"),
            _("1. 按上表顺序逐文件上传，逐项核对类型与顺序。"),
            _("2. 确认主稿与源文件为 Manuscript，图像为 Figure。"),
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def _probe_engine(engine: str) -> tuple[str, str]:
    """探测引擎版本首行与 TeX 发行版；探测失败返回占位文案，不阻断打包。"""
    import shutil
    import subprocess

    binary = engine.lower()
    distribution = "MiKTeX" if any(shutil.which(marker) for marker in _MIKTEX_MARKERS) else _("TeX Live / 其他")
    try:
        proc = subprocess.run(
            [binary, "--version"], capture_output=True, text=True, timeout=20, check=False
        )
        first = (proc.stdout or proc.stderr).strip().splitlines()
        version = first[0] if first else _("未知")
    except (OSError, subprocess.TimeoutExpired):
        version = _("未找到引擎")
    return version, distribution


def _validation_warning_items(validation: EmValidation) -> list[tuple[str, list[str]]]:
    """告警级验证信号：未定义交叉引用 / 文献引用；不阻断候选包发布。

    返回 ``(标签, 名称清单)`` 列表，供面板黄色告警与诊断日志复用同一口径。
    """
    items: list[tuple[str, list[str]]] = []
    if validation.undefined_refs:
        items.append((_("未定义交叉引用"), validation.undefined_refs))
    if validation.undefined_citations:
        items.append((_("未定义文献引用"), validation.undefined_citations))
    return items


def _default_em_validator(
    unpacked: Path,
    project_name: str,
    engine: str,
    *,
    shell_escape: str | bool,
    interaction: str | None,
    extra_args: list[str] | None,
    max_extra: int,
    index: IndexOptions = DEFAULT_INDEX_OPTIONS,
    on_validation_round: Callable[[str, int, float], None] | None = None,
) -> EmValidation:
    """在解包目录里复用现有引擎选择与编译流程做一次验证构建。"""
    import contextlib

    from .core import engine as engine_module
    from .core.plan import BuildPlan

    validation = EmValidation(engine=engine)
    out_files = [f"{project_name}{suffix}" for suffix in OUT_SUFFIXES]
    aux_files = [f"{project_name}{suffix}" for suffix in AUX_SUFFIXES]
    round_times: list[float] = []

    def _on_round(round_no: int, seconds: float) -> None:
        round_times.append(seconds)
        if on_validation_round is not None:
            on_validation_round(engine, round_no, seconds)

    try:
        with contextlib.chdir(unpacked):
            plan = BuildPlan(
                project_name=project_name,
                engine=engine,
                out_files=tuple(out_files),
                aux_files=tuple(aux_files),
                outdir=str(unpacked / "Build"),
                auxdir=str(unpacked / "Auxiliary"),
                non_quiet=False,
                draft=False,
                shell_escape=shell_escape,
                synctex=False,
                native=False,
                extra_args=tuple(extra_args or ()),
                interaction=interaction,
                jobname=project_name,
                max_extra=max_extra,
                quiet=True,
                index=index,
            )
            engine_module.run(plan, round_callback=_on_round)
    except PyTeXMKError as exc:
        validation.ok = False
        validation.error = _("编译进程退出码 ") + str(exc.code)
    except SystemExit as exc:
        validation.ok = False
        validation.error = _("编译进程退出码 ") + str(exc.code)
    except Exception as exc:  # 验证阶段兜底：错误落诊断日志，不在打包期中断其它流程
        validation.ok = False
        validation.error = f"{type(exc).__name__}: {exc}"

    aux_dir = unpacked / "Auxiliary"
    out_dir = unpacked / "Build"
    validation.rounds = _read_rounds(aux_dir)
    log_path = _locate_build_file(aux_dir, unpacked, f"{project_name}.log")
    log_content = (
        log_path.read_text(encoding="utf-8", errors="replace") if log_path and log_path.exists() else ""
    )
    from .core import detector as det

    validation.undefined_refs = sorted(
        {m.group(1) for m in det._UNDEFINED_REF_PATTERN.finditer(log_content)}
    )
    validation.undefined_citations = sorted(
        {m.group(1) for m in re.finditer(r"LaTeX Warning: Citation `([^']+)'", log_content)}
    )
    validation.missing_files = sorted(
        {m.group(1) for m in _MISSING_FILE_RE.finditer(log_content)}
        | {m.group(1) for m in _NO_FILE_RE.finditer(log_content)}
    )

    from .core.diagnostics import report_summary

    with contextlib.chdir(unpacked):
        summary = report_summary(
            project_name,
            str(log_path.parent if log_path is not None else aux_dir),
            root_file=f"{project_name}.tex",
            translate_fn=set_language("diagnostics"),
            capture=True,
            include_summary_command=False,
        )
    validation.round_times = round_times
    validation.summary_available = summary.available
    validation.summary_errors = summary.errors
    validation.summary_warnings = summary.warnings
    validation.summary_typesetting = summary.typesetting
    validation.warning_block = summary.warning_block

    pdf_path: Path | None = None
    for base in (out_dir, unpacked):
        candidate = base / f"{project_name}.pdf"
        if candidate.is_file():
            pdf_path = candidate.resolve()
            break
    if pdf_path:
        pages, _size = _pdf_summary(pdf_path)
        validation.pdf_pages = pages
    else:
        validation.ok = False
        if not validation.error:
            validation.error = _("验证构建未生成 PDF（请检查日志中的缺失文件或编译错误）")
    # 阻断级：缺失文件。未定义交叉引用 / 文献引用属告警级，只记录不阻断发布。
    if validation.missing_files:
        validation.ok = False
    validation.engine_version, validation.distribution = _probe_engine(engine)
    return validation


def _run_validation(
    validator,
    candidate_zip: Path,
    unpack_parent: Path,
    project_name: str,
    engine: str,
    *,
    shell_escape: str | bool,
    interaction: str | None,
    extra_args: list[str] | None,
    max_extra: int,
    index: IndexOptions = DEFAULT_INDEX_OPTIONS,
    on_validation_start: Callable[[], None] | None,
    on_validation_round: Callable[[str, int, float], None] | None,
) -> EmValidation:
    """解包候选 ZIP 并用本机引擎编译验证一次；``validator`` 缺省走默认验证器。"""
    if on_validation_start is not None:
        on_validation_start()
    unpacked = unpack_parent / "verify"
    unpacked.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(candidate_zip) as zf:
        zf.extractall(unpacked)
    if not (unpacked / f"{project_name}.tex").exists():
        return EmValidation(ok=False, engine=engine, error=_("主入口缺失: ") + f"{project_name}.tex")
    options = {
        "shell_escape": shell_escape,
        "interaction": interaction,
        "extra_args": extra_args,
        "max_extra": max_extra,
    }
    if validator is not None:
        return validator(unpacked, project_name, engine, **options)
    return _default_em_validator(
        unpacked,
        project_name,
        engine,
        index=index,
        on_validation_round=on_validation_round,
        **options,
    )


def _em_diagnostic_text(
    result: PackResult,
    *,
    backends: list[str],
    validation: EmValidation | None,
) -> str:
    lines = [
        _("# PyTeXMK EM 投稿包诊断日志"),
        f"{_('# 生成时间')}: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"{_('# 包文件')}: {result.zip_path}",
        f"{_('# 包内文件')}: {len(result.files)}",
        f"# SHA-256: {result.sha256}",
        "",
        _("## 验证结论"),
    ]
    if validation is None:
        lines.append(_("- 未执行编译验证。"))
    elif validation.ok:
        lines.append(_("- 候选 ZIP 本机编译验证通过。"))
        if validation.engine:
            lines.append(
                f"{_('- 引擎')}: {validation.engine} {validation.engine_version}"
                f"（{validation.distribution}）"
            )
        if validation.pdf_pages is not None:
            lines.append(f"{_('- 验证 PDF 页数')}: {validation.pdf_pages}")
        if result.notes_path is not None:
            lines.append(f"{_('- 上传指南')}: {result.notes_path}")
        for label, names in _validation_warning_items(validation):
            lines.append(f"- {label}: {', '.join(names)}")
    else:
        lines.append(_("- 候选 ZIP 本机编译验证未通过；已保留上次成功的 ZIP。"))
        if result.notes_path is not None:
            lines.append(f"{_('- 上次成功包指南')}: {result.notes_path}")
        if validation.error:
            lines.append(f"{_('- 错误')}: {validation.error}")
        if validation.undefined_refs:
            lines.append(
                f"{_('- 未定义交叉引用')}: {', '.join(validation.undefined_refs)}"
            )
        if validation.undefined_citations:
            lines.append(
                f"{_('- 未定义文献引用')}: {', '.join(validation.undefined_citations)}"
            )
        if validation.missing_files:
            lines.append(f"{_('- 缺失文件')}: {', '.join(validation.missing_files)}")
    if backends:
        lines.append(f"{_('- 检测到的后端')}: {', '.join(backends)}")

    if result.warnings:
        lines.extend(["", _("## 告警")])
        lines.extend(f"- {warning}" for warning in result.warnings)

    lines.extend(["", _("## 包内文件（按指南顺序）")])
    lines.extend(f"- {entry['order']}. [{entry['type']}] {entry['file']} — {entry['purpose']}" for entry in result.em_entries)
    return "\n".join(lines) + "\n"


def build_pack_em(
    root: str | Path,
    project_name: str,
    outdir: str | Path,
    auxdir: str | Path,
    *,
    pdf_name: str | None,
    submit_dir: str | Path,
    reproducible: bool,
    extra_files: list[str] | None,
    validator,
    engine: str | None,
    shell_escape: str | bool,
    interaction: str | None,
    extra_args: list[str] | None,
    max_extra: int,
    index: IndexOptions = DEFAULT_INDEX_OPTIONS,
    on_validation_start: Callable[[], None] | None = None,
    on_validation_round: Callable[[str, int, float], None] | None = None,
) -> PackResult:
    """EM 平铺包：收集依赖 → 平铺改写 → 从原项目 auxdir 收本轮产物 → 解包验证 ZIP → 落最终包。"""
    root = Path(root).resolve()
    auxdir = Path(auxdir)
    outdir = Path(outdir)
    build_name = pdf_name or project_name
    warnings: list[str] = []
    engine_warning = _engine_mismatch_warning(auxdir, root, project_name, engine)
    if engine_warning:
        warnings.append(engine_warning)

    main_source = root / f"{project_name}.tex"
    if not main_source.exists():
        raise FileNotFoundError(_("主文件不存在，无法生成 EM 投稿包: ") + str(main_source))

    fls = _require_fls(root, auxdir, build_name, main_source)
    candidates = _em_candidates(root, fls, extra_files)
    tex_sources = [p for p in candidates if p.suffix.lower() == ".tex"]
    extra, ref_index = _em_scan_static(root, tex_sources)
    candidates = _em_dedupe(candidates + extra)
    if main_source.resolve() not in {p.resolve() for p in candidates}:
        candidates.append(main_source)

    flat_map, name_warnings = _em_flatten(root, candidates)
    warnings.extend(name_warnings)
    # 主入口固定平铺名，不参与消歧前缀。
    main_flat = f"{project_name}.tex"
    main_invalid = _invalid_flat_name(main_flat)
    if main_invalid is not None:
        raise EmPackError(
            _("文件名非法或为系统保留名，未自动改名"),
            missing=[f"{main_source.as_posix()} → {main_flat}（{main_invalid}）"],
        )
    flat_map[main_source.resolve()] = main_flat

    staging_parent = Path(tempfile.mkdtemp(prefix="pytexmk_em_"))
    staging = staging_parent / project_name
    staging.mkdir(parents=True)

    issues: list[str] = []
    staged: list[str] = []
    flat_by_rel = {_rel_posix(root, source): flat for source, flat in flat_map.items()}

    try:
        # 1) 平铺暂存源文件；静态路径改写与收集共用同一套解析索引。
        for resolved, flat in sorted(flat_map.items(), key=lambda kv: kv[1]):
            rel = Path(_rel_posix(root, resolved))
            target = staging / flat
            if resolved.suffix.lower() == ".tex":
                text = resolved.read_text(encoding="utf-8", errors="replace")
                rewritten = _em_rewrite_tex(
                    text, rel, flat_by_rel, root, issues, ref_index
                )
                target.write_text(rewritten, encoding="utf-8")
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                resolved.copy(target, preserve_metadata=True)
            staged.append(flat)

        if issues:
            raise EmPackError(_("存在无法自动解析的动态路径"), missing=issues)

        # 2) 从原项目本轮 auxdir 收录文献/索引产物；不再在平铺暂存稿另跑一次构建，
        #    也不回读旧目录里过期的同名 .nls / .ind。
        from .core import detector as det

        aux_path = _locate_build_file(auxdir, root, f"{project_name}.aux")
        bcf_path = _locate_build_file(auxdir, root, f"{project_name}.bcf")
        aux_content = det._read_file_content(aux_path) if aux_path and aux_path.exists() else ""
        bcf_content = det._read_file_content(bcf_path) if bcf_path and bcf_path.exists() else ""
        info = _em_detect_backends(aux_content, bcf_content)
        artifacts, backends, fatal, optional = _em_collect_artifacts(
            root, auxdir, project_name, info
        )
        if fatal:
            raise EmPackError(_("EM 打包缺少必备产物"), task=_("文献/索引"), missing=fatal)
        warnings.extend(_("缺少可选日志文件: ") + name for name in optional)

        # 3) 产物并入平铺映射；统一根层级 / 大小写 / 指南名冲突检查，防止暂存覆盖。
        artifact_flats: list[str] = []
        existing = {name.lower() for name in staged}
        existing_resolved = {path.resolve() for path in flat_map}
        for artifact in artifacts:
            if artifact.resolve() in existing_resolved:
                continue
            flat = artifact.name
            if flat.lower() in existing:
                prefix = artifact.parent.stem or "art"
                flat = f"{prefix}-{artifact.name}"
            invalid_reason = _invalid_flat_name(flat)
            if invalid_reason is not None:
                raise EmPackError(
                    _("文件名非法或为系统保留名，未自动改名"),
                    missing=[f"{artifact.as_posix()} → {flat}（{invalid_reason}）"],
                )
            if flat.lower() in existing:
                raise EmPackError(_("平铺文件名冲突，无法自动消歧"), missing=[artifact.name])
            flat_map[artifact] = flat
            target = staging / flat
            if artifact.resolve() != target.resolve():
                artifact.copy(target, preserve_metadata=True)
            staged.append(flat)
            existing.add(flat.lower())
            artifact_flats.append(flat)

        entries: list[EmEntry] = []
        for flat in staged:
            rel = next(
                (rel_key for rel_key, name in flat_by_rel.items() if name == flat), flat
            )
            kind, em_type, purpose, rank = _em_classify(
                flat, is_main=(flat == f"{project_name}.tex")
            )
            entries.append(
                EmEntry(
                    flat=flat, rel=rel, kind=kind, em_type=em_type,
                    purpose=purpose, purpose_rank=rank,
                )
            )
        ordered = _em_order_entries(entries, project_name)

        submit = Path(submit_dir)
        if not submit.is_absolute():
            submit = root / submit
        submit.mkdir(parents=True, exist_ok=True)
        final_zip = submit / f"{project_name}-em-submission.zip"
        previous_zip = final_zip if final_zip.exists() else None
        # 上传指南随包外发布：ZIP 内只留实际投稿文件，整包上传时无需再进网站删除作者说明。
        notes_path = submit / f"{project_name}-em-submission-notes.md"
        previous_notes = notes_path if notes_path.exists() else None

        candidate_zip = staging_parent / "candidate.zip"
        _write_zip(staging, staged, candidate_zip, reproducible=reproducible)

        # 4) 解包验证待发布 ZIP；同时单独核对 ZIP 本身是否已含本轮产物。
        validation = _run_validation(
            validator,
            candidate_zip,
            staging_parent,
            project_name,
            engine or "XeLaTeX",
            shell_escape=shell_escape,
            interaction=interaction,
            extra_args=extra_args,
            max_extra=max_extra,
            index=index,
            on_validation_start=on_validation_start,
            on_validation_round=on_validation_round,
        )
        validation.backends = backends

        with zipfile.ZipFile(candidate_zip) as zf:
            zip_names = {name.lower() for name in zf.namelist()}
        missing_in_zip = [name for name in artifact_flats if name.lower() not in zip_names]
        if missing_in_zip:
            validation.ok = False
            validation.missing_files = sorted(set(validation.missing_files + missing_in_zip))

        entry_dicts = [
            {"order": e.order, "type": e.em_type, "file": e.flat, "purpose": e.purpose}
            for e in ordered
        ]

        if not validation.ok:
            # 验证失败：保留上次成功 ZIP 及其对应指南，只写本次诊断；候选包不落最终目录。
            result = PackResult(
                zip_path=previous_zip if previous_zip is not None else final_zip,
                files=staged,
                compat=CompatReport(),
                preset=EM_PRESET,
                em_entries=entry_dicts,
                em_validation=validation,
                em_ok=False,
                notes_path=previous_notes,
                warnings=warnings,
            )
            result.log_path = submit / f"{project_name}-em-submission.log"
            result.log_path.write_text(
                _em_diagnostic_text(result, backends=backends, validation=validation),
                encoding="utf-8",
            )
            return result

        # 指南回填验证结论后再落盘，保证清单、结论与 ZIP 一致。
        notes = _build_em_guide(
            ordered, project_name=project_name, backends=backends, validation=validation
        )
        notes_path.write_text(notes, encoding="utf-8")
        _write_zip(staging, staged, final_zip, reproducible=reproducible)
        with final_zip.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()

        # 页数取本次验证的临时 PDF；发行版 / 引擎版本 / 时间只进包外诊断日志。
        result = PackResult(
            zip_path=final_zip,
            files=staged,
            compat=CompatReport(),
            pdf_pages=validation.pdf_pages,
            sha256=digest,
            rounds=_read_rounds(auxdir),
            preset=EM_PRESET,
            em_entries=entry_dicts,
            em_validation=validation,
            em_ok=True,
            notes_path=notes_path,
            warnings=warnings
            + [
                f"{label}: {', '.join(names)}"
                for label, names in _validation_warning_items(validation)
            ],
        )
        result.log_path = result.zip_path.with_suffix(".log")
        result.log_path.write_text(
            _em_diagnostic_text(result, backends=backends, validation=validation),
            encoding="utf-8",
        )
        return result
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)
