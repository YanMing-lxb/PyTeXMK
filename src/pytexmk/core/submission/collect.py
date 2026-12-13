"""投稿包依赖收集：.fls 解析、硬前置校验、PDF/轮数/陈旧源码等事实采集。"""

from collections.abc import Iterable
from pathlib import Path

from ...base.i18n import set_language
from ...io.layout import (
    FLS_IGNORED_SUFFIXES,
    SUBMISSION_EXCLUDED_DIRS,
)
from ...io.pdf import inspect_pdf
from ...io.texfiles import iter_fls_inputs

_ = set_language("submission")


def is_excluded_submission_path(relative: Path) -> bool:
    """投稿包收集时的目录排除规则（两种来源共用同一套语义）。"""
    return any(
        part.startswith(".") or part in SUBMISSION_EXCLUDED_DIRS
        for part in relative.parts[:-1]
    )


def fls_files(root: Path, fls: Path) -> list[Path]:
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
        if is_excluded_submission_path(relative):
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


def require_fls(root: Path, auxdir: Path, build_name: str, main_source: Path) -> Path:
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
        candidates = fls_files(root, fls)
        if not candidates:
            reason = _(".fls 中没有可识别的项目内 INPUT 记录")
        else:
            main_resolved = main_source.resolve()
            if not any(path.resolve() == main_resolved for path in candidates):
                reason = _(".fls 未覆盖当前主文件")
    if reason is not None:
        raise MissingFlsError(reason, main_file=main_source, fls_path=fls)
    return fls


def pdf_summary(pdf: Path | None) -> tuple[int | None, int | None]:
    """PDF 页数与体积的展示口径（投影 :func:`pytexmk.io.pdf.inspect_pdf`）。

    页数解析与缓存统一由 io 层承担（键含纳秒 mtime，文件一改就重算，容量也有
    上限）；本层只做展示投影：缺失/不可读 → ``(None, None)``，其余沿用检查结果
    （无法解析或头部不是 ``%PDF`` 时页数为 ``None``，体积仍可展示）。
    """
    if pdf is None:
        return None, None
    status = inspect_pdf(pdf)
    if status.reason == "missing":
        return None, None
    return status.pages, status.size


def read_rounds(auxdir: Path) -> int | None:
    """从共享状态文件读上一次构建的轮数；缺失/损坏时返回 None。"""
    from pytexlogs import ProjectStateStore

    build = ProjectStateStore(auxdir).get_section("pytexmk", "build")
    return build.get("round")


def stale_sources(pdf: Path, sources: Iterable[Path], root: Path) -> list[str]:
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
    """从原始构建 ``.log`` 头部推断引擎展示名；识别不出 / 无日志返回 ``None``。

    引擎嗅探由库 ``sniff_tex_engine`` 完成（返回 registry step 名）；老式 DVI
    ``latex`` 与常规 LaTeX 引擎不可比，按识别不出处理。
    """
    if log_path is None or not log_path.exists():
        return None
    from pytexlogs import sniff_tex_engine

    from ..project import standardize_name

    step = sniff_tex_engine(log_path)
    if step in (None, "latex"):
        return None
    return standardize_name(step)


def engine_mismatch_warning(
    auxdir: Path, root: Path, project_name: str, engine: str | None
) -> str | None:
    """比对原始构建日志引擎与本次打包使用引擎；错配返回告警文案，一致/不可比对返回 ``None``。

    只告警不阻断：日志缺失或 banner 识别不出时不猜引擎；``engine`` 缺省（未指定）
    也不比对。
    """
    if not engine:
        return None
    inferred = _infer_engine_from_log(
        locate_build_file(auxdir, root, f"{project_name}.log")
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


def locate_build_file(auxdir: Path, root: Path, name: str) -> Path | None:
    for base in (auxdir, root):
        candidate = base / name
        if candidate.is_file():
            return candidate.resolve()
    return None


def resolve_data_file(root: Path, auxdir: Path, name: str, suffix: str) -> Path | None:
    for candidate in (root / f"{name}{suffix}", root / name, auxdir / f"{name}{suffix}", auxdir / name):
        if candidate.is_file():
            return candidate.resolve()
    return None
