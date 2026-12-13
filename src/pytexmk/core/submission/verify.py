"""候选投稿包的本机编译验证：解包、编译、汇总阻断级与告警级结论。"""

import os
import re
import shutil
import tempfile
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
from ..shared.signals import UNDEFINED_CITATION_ONLY, UNDEFINED_REFERENCE_ONLY
from .collect import locate_build_file, pdf_summary, read_rounds
from .model import EmValidation

_ = set_language("submission")


_MISSING_FILE_RE = re.compile(r"! LaTeX Error: File `([^']+)' not found")


# 文件名里允许出现点（``chap-1.rev.tex``）；只要求以空白分隔、以句点收尾。
_NO_FILE_RE = re.compile(r"No file ([^\s]+\.\w+)\.")


_MIKTEX_MARKERS = ("initexmf", "miktex-pdflatex", "miktex-xetex", "miktex-lualatex")

#: 一次进程内反复出包时，同一条 PATH 下的引擎探测结果不会变化。键里带
#: PATH 指纹，用户切换 TeX 发行版/新增 bin 目录后自动失效；同一 PATH 下
#: 原地升级工具版本不失效（版本只用于报告展示，不参与决策）。
_PROBE_CACHE: dict[tuple[str, str], tuple[str, str]] = {}
_PROBE_CACHE_LIMIT = 16


def _reset_probe_cache() -> None:
    """清空引擎探测缓存（测试与显式刷新用）。"""
    _PROBE_CACHE.clear()


def _probe_engine(engine: str) -> tuple[str, str]:
    """探测引擎版本首行与 TeX 发行版；探测失败返回占位文案，不阻断打包。"""
    import subprocess

    key = (engine.lower(), os.environ.get("PATH", ""))
    cached = _PROBE_CACHE.get(key)
    if cached is not None:
        return cached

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
    result = (version, distribution)
    _PROBE_CACHE[key] = result
    if len(_PROBE_CACHE) > _PROBE_CACHE_LIMIT:
        _PROBE_CACHE.pop(next(iter(_PROBE_CACHE)))
    return result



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


def missing_files_from_log(log_content: str) -> list[str]:
    """从 ``.log`` 提取缺失文件（``File `x' not found`` 与 ``No file x.``）。"""
    return sorted(
        {m.group(1) for m in _MISSING_FILE_RE.finditer(log_content)}
        | {m.group(1) for m in _NO_FILE_RE.finditer(log_content)}
    )


def undefined_keys_from_log(log_content: str) -> tuple[list[str], list[str]]:
    """分别抽取未定义交叉引用与未定义文献键。

    库的合并正则（``UNDEFINED_REF_PATTERN``）只用于日志签名差分；展示层若也用它
    取 ``undefined_refs``，缺失的文献键就会同时出现在“未定义引用”与“未定义文献”
    两行，按引用数统计也会偏大。
    """
    refs = sorted({m.group(1) for m in UNDEFINED_REFERENCE_ONLY.finditer(log_content)})
    citations = sorted({m.group(1) for m in UNDEFINED_CITATION_ONLY.finditer(log_content)})
    return refs, citations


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
    validation.undefined_refs, validation.undefined_citations = undefined_keys_from_log(
        log_content
    )
    validation.missing_files = missing_files_from_log(log_content)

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


def _prepare_unpack_dir(unpack_parent: Path) -> tuple[Path, Path | None]:
    """准备本次验证的解包目录，返回 ``(目录, 需要收尾的 fallback)``。

    正常路径复用 ``verify/``，保留现场便于排查；若旧目录被占用无法清空，
    则改用系统临时目录，并把它交给调用方在验证结束后删除。fallback 不放在
    项目目录里，避免极端锁定场景在用户仓库里累积 ``verify-*``。
    """
    unpacked = unpack_parent / "verify"
    # 同一父目录可能被多次验证复用（库调用、重跑打包）：先清空再解包。
    # 只 extractall 覆盖写会留下上一轮独有的文件（PDF/aux/日志），
    # 让"本次验证没产出 PDF"或"引用了过期 log"的判定读到旧证据。
    # 兼容 verify 位置被普通文件/链接占用的异常现场，避免 rmtree 直接抛错。
    if unpacked.is_symlink() or unpacked.is_file():
        unpacked.unlink(missing_ok=True)
    elif unpacked.is_dir():
        shutil.rmtree(unpacked, ignore_errors=True)
    unpacked.mkdir(parents=True, exist_ok=True)
    # Windows 上上一轮的 PDF 可能正被阅读器占用，rmtree(ignore_errors=True)
    # 会留下残骸；此时绝不能继续往旧目录里解包，否则又会读到过期 PDF/日志。
    try:
        leftovers = any(unpacked.iterdir())
    except OSError:
        leftovers = True
    if leftovers:
        fallback = Path(tempfile.mkdtemp(prefix="pytexmk-verify-"))
        return fallback, fallback
    return unpacked, None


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
    unpacked, fallback = _prepare_unpack_dir(unpack_parent)
    try:
        try:
            with zipfile.ZipFile(candidate_zip) as zf:
                zf.extractall(unpacked)
        except (zipfile.BadZipFile, OSError) as exc:
            # 候选包由本进程刚写出；走到这里通常是磁盘/杀毒软件截断，或
            # 调用方传入了损坏路径。报告成验证失败，而不是让打包流程崩掉。
            return EmValidation(
                ok=False,
                engine=engine,
                error=f"{type(exc).__name__}: {exc}",
            )
        if not (unpacked / f"{project_name}.tex").exists():
            return EmValidation(
                ok=False,
                engine=engine,
                error=_("主入口缺失: ") + f"{project_name}.tex",
            )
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
    finally:
        # 结果对象不持有解包路径；fallback 用完即删。删除失败只可能是文件仍被
        # 占用，留给系统临时目录清理，不影响本次验证结果。
        if fallback is not None:
            shutil.rmtree(fallback, ignore_errors=True)


