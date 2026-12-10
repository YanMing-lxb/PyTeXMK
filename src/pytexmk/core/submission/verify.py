"""候选投稿包的本机编译验证：解包、编译、汇总阻断级与告警级结论。"""

import re
import shutil
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ...base.exit import PyTeXMKError
from ...base.i18n import set_language
from ...io.layout import (
    AUX_SUFFIXES,
    OUT_SUFFIXES,
)
from ..plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from .collect import _locate_build_file, _pdf_summary, _read_rounds
from .compat import CompatReport

if TYPE_CHECKING:
    from .pack import PackResult

_ = set_language("submission")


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


_MISSING_FILE_RE = re.compile(r"! LaTeX Error: File `([^']+)' not found")


_NO_FILE_RE = re.compile(r"No file ([^\s.]+\.\w+)\.")


_MIKTEX_MARKERS = ("initexmf", "miktex-pdflatex", "miktex-xetex", "miktex-lualatex")


def _probe_engine(engine: str) -> tuple[str, str]:
    """探测引擎版本首行与 TeX 发行版；探测失败返回占位文案，不阻断打包。"""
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

    from .. import engine as engine_module
    from ..plan import BuildPlan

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
    from .. import detector as det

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

    from ..diagnostics import report_summary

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


def _sanitize_manifest_lines(sanitized: list[str]) -> list[str]:
    """导言区净化记录。"""
    return [_("## 导言区净化"), *(f"- {note}" for note in sanitized), ""]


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
