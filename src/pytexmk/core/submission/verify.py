"""候选投稿包的本机编译验证：解包、编译、汇总阻断级与告警级结论。"""

import re
import shutil
import zipfile
from collections.abc import Callable
from pathlib import Path

from ...base.errors import PyTeXMKError
from ...base.i18n import set_language
from ...io.layout import (
    AUX_SUFFIXES,
    OUT_SUFFIXES,
)
from ..shared.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from ..shared.signals import UNDEFINED_REF_PATTERN
from .collect import locate_build_file, pdf_summary, read_rounds
from .model import EmValidation

_ = set_language("submission")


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



def _validation_plan(
    unpacked: Path,
    project_name: str,
    engine: str,
    *,
    shell_escape: str | bool,
    interaction: str | None,
    extra_args: list[str] | None,
    max_extra: int,
    index: IndexOptions,
):
    from ..shared.plan import BuildPlan

    out_files = [f"{project_name}{suffix}" for suffix in OUT_SUFFIXES]
    aux_files = [f"{project_name}{suffix}" for suffix in AUX_SUFFIXES]
    return BuildPlan(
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


def _run_validation_build(plan, unpacked: Path, validation: EmValidation, on_round) -> None:
    """在解包目录执行验证构建，把失败写回验证结果。"""
    import contextlib

    from .. import engine as engine_module

    try:
        with contextlib.chdir(unpacked):
            engine_module.run(plan, round_callback=on_round)
    except PyTeXMKError as exc:
        validation.ok = False
        validation.error = _("编译进程退出码 ") + str(exc.code)
    except SystemExit as exc:
        validation.ok = False
        validation.error = _("编译进程退出码 ") + str(exc.code)
    except Exception as exc:  # 验证阶段兜底：错误落诊断日志，不在打包期中断其它流程
        validation.ok = False
        validation.error = f"{type(exc).__name__}: {exc}"


def _load_validation_evidence(
    validation: EmValidation,
    unpacked: Path,
    project_name: str,
    round_times: list[float],
) -> None:
    """读取日志与诊断摘要，填充引用/文献/缺失文件与告警统计。"""
    import contextlib

    from ..reporting.diagnostics import analyze_summary

    aux_dir = unpacked / "Auxiliary"
    validation.rounds = read_rounds(aux_dir)
    log_path = locate_build_file(aux_dir, unpacked, f"{project_name}.log")
    log_content = (
        log_path.read_text(encoding="utf-8", errors="replace")
        if log_path and log_path.exists()
        else ""
    )
    validation.undefined_refs = sorted(
        {m.group(1) for m in UNDEFINED_REF_PATTERN.finditer(log_content)}
    )
    validation.undefined_citations = sorted(
        {m.group(1) for m in re.finditer(r"LaTeX Warning: Citation `([^']+)'", log_content)}
    )
    validation.missing_files = sorted(
        {m.group(1) for m in _MISSING_FILE_RE.finditer(log_content)}
        | {m.group(1) for m in _NO_FILE_RE.finditer(log_content)}
    )

    with contextlib.chdir(unpacked):
        summary = analyze_summary(
            project_name,
            str(log_path.parent if log_path is not None else aux_dir),
            root_file=f"{project_name}.tex",
            translate_fn=set_language("diagnostics"),
        )
    validation.round_times = round_times
    validation.summary_available = summary.available
    validation.summary_errors = summary.errors
    validation.summary_warnings = summary.warnings
    validation.summary_typesetting = summary.typesetting
    validation.warning_summary = summary


def _set_validation_pdf(
    validation: EmValidation, unpacked: Path, project_name: str
) -> None:
    """定位验证产出的 PDF；缺失时记录阻断原因。"""
    out_dir = unpacked / "Build"
    pdf_path: Path | None = None
    for base in (out_dir, unpacked):
        candidate = base / f"{project_name}.pdf"
        if candidate.is_file():
            pdf_path = candidate.resolve()
            break
    if pdf_path:
        pages, _size = pdf_summary(pdf_path)
        validation.pdf_pages = pages
        return
    validation.ok = False
    if not validation.error:
        validation.error = _("验证构建未生成 PDF（请检查日志中的缺失文件或编译错误）")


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
    validation = EmValidation(engine=engine)
    round_times: list[float] = []

    def _on_round(round_no: int, seconds: float) -> None:
        round_times.append(seconds)
        if on_validation_round is not None:
            on_validation_round(engine, round_no, seconds)

    plan = _validation_plan(
        unpacked,
        project_name,
        engine,
        shell_escape=shell_escape,
        interaction=interaction,
        extra_args=extra_args,
        max_extra=max_extra,
        index=index,
    )
    _run_validation_build(plan, unpacked, validation, _on_round)
    _load_validation_evidence(validation, unpacked, project_name, round_times)
    _set_validation_pdf(validation, unpacked, project_name)
    # 阻断级：缺失文件。未定义交叉引用 / 文献引用属告警级，只记录不阻断发布。
    if validation.missing_files:
        validation.ok = False
    validation.engine_version, validation.distribution = _probe_engine(engine)
    return validation


def run_validation(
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


