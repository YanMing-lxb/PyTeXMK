"""投稿包依赖收集：.fls 解析、硬前置校验、PDF/轮数/陈旧源码等事实采集。"""

import json
import re
from collections.abc import Iterable
from pathlib import Path

from ...base.i18n import set_language
from ...io.layout import (
    FLS_IGNORED_SUFFIXES,
    SUBMISSION_EXCLUDED_DIRS,
)
from ...io.texfiles import iter_fls_inputs

_ = set_language("submission")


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


_ENGINE_BANNER_RE = re.compile(r"This is\s+(XeTeX|pdfTeX|LuaTeX)\b", re.IGNORECASE)


_ENGINE_BANNER_CANON = {
    "xetex": "XeLaTeX",
    "pdftex": "PdfLaTeX",
    "luatex": "LuaLaTeX",
}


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
    from ..project import standardize_name

    selected = standardize_name(engine)
    if selected == inferred:
        return None
    return (
        _("原始构建使用 %(log_engine)s，本次打包验证使用 %(engine)s，请确认引擎一致: ")
        % {"log_engine": inferred, "engine": selected}
    )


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
