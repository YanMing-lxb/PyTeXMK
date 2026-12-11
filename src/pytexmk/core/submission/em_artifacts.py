"""EM 构建产物收集与上传分类。"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from ...base.i18n import set_language
from ..shared.signals import (
    BIB2GLS_AUX_PATTERN,
    BIB2GLS_BCF_PATTERN,
    BIBER_BIB_PATTERN,
    BIBER_PATTERN,
    BIBTEX_BIB_PATTERN,
    BIBTEX_PATTERN,
    BIBTEX_STYLE_PATTERN,
    read_file_content,
)
from ..tools import indextools as det_indextools
from .collect import locate_build_file, resolve_data_file
from .em import (
    EM_FIGURE_SUFFIXES,
    EM_INDEX_ARTIFACT_SUFFIXES,
    EM_OFFICIAL_INDEX_SUFFIXES,
)
from .em_scan import em_dedupe
from .model import EmEntry

_ = set_language("submission")


@dataclass
class _EmBackends:
    """从本轮构建产物里判出的文献 / 术语表后端（规则对齐 detection 检测）。"""

    bib_engine: str | None = None
    bib_names: list[str] = field(default_factory=list)
    bib2gls: bool = False
    embedded: bool = False


def em_detect_backends(aux_content: str, bcf_content: str) -> _EmBackends:
    """复用 detection 的模式判定后端；外部后端优先于内嵌 ``\\bibcite``。

    收敛后的 BibTeX ``.aux`` 同时含 ``\\bibdata`` 与 ``\\bibcite``：若先按
    ``\\bibcite`` 判成内嵌文献表，就会漏收 ``.bbl``。bib2gls 与文献引擎解耦，
    必须独立识别，纯术语表文档也能命中。
    """
    info = _EmBackends()
    info.bib2gls = bool(
        BIB2GLS_AUX_PATTERN.search(aux_content)
        or (bcf_content and BIB2GLS_BCF_PATTERN.search(bcf_content))
    )
    if BIBER_PATTERN.search(aux_content) and bcf_content:
        datasources = [x.strip() for x in BIBER_BIB_PATTERN.findall(bcf_content) if x.strip()]
        if datasources:
            info.bib_engine = "biber"
            info.bib_names = datasources
    elif BIBTEX_PATTERN.search(aux_content):
        info.bib_engine = "bibtex"
        bib_match = BIBTEX_BIB_PATTERN.search(aux_content)
        if bib_match:
            info.bib_names = [x.strip() for x in bib_match.group(1).split(",") if x.strip()]
    info.embedded = info.bib_engine is None and bool(re.search(r"\\bibcite", aux_content))
    return info


def em_collect_artifacts(
    build_root: Path, auxdir: Path, jobname: str, info: _EmBackends
) -> tuple[list[Path], list[str], list[str], list[str]]:
    """收集**本轮构建**生成的文献 / 索引产物。

    只扫传入的 auxdir（平铺暂存稿本轮产物），不回读旧工程 Auxiliary，避免把
    过期的 ``.nls`` / ``.ind`` 或无关命名索引带入包内。返回
    ``(产物, 后端名, 必备缺失, 可选缺失)``。
    """
    artifacts: list[Path] = []
    backends: list[str] = []
    fatal: list[str] = []
    optional: list[str] = []

    aux_content, bcf_content, log_content = _read_build_texts(auxdir, build_root, jobname)
    _collect_bibliography(
        info, aux_content, build_root, auxdir, jobname, artifacts, backends, fatal
    )
    _collect_bib2gls(
        info, bcf_content, build_root, auxdir, artifacts, backends
    )
    _collect_nomencl(auxdir, build_root, jobname, artifacts, backends, fatal)
    _collect_indexes(auxdir, build_root, jobname, artifacts, backends, fatal, optional)
    _collect_glossaries(
        info, aux_content, log_content, auxdir, build_root, jobname,
        artifacts, backends, fatal, optional,
    )
    return em_dedupe(artifacts), backends, fatal, optional


def _read_build_texts(auxdir: Path, build_root: Path, jobname: str) -> tuple[str, str, str]:
    aux_path = locate_build_file(auxdir, build_root, f"{jobname}.aux")
    aux_content = read_file_content(aux_path) if aux_path and aux_path.exists() else ""
    bcf_path = locate_build_file(auxdir, build_root, f"{jobname}.bcf")
    bcf_content = read_file_content(bcf_path) if bcf_path and bcf_path.exists() else ""
    log_path = locate_build_file(auxdir, build_root, f"{jobname}.log")
    log_content = read_file_content(log_path) if log_path and log_path.exists() else ""
    return aux_content, bcf_content, log_content


def _collect_bibliography(
    info: _EmBackends,
    aux_content: str,
    build_root: Path,
    auxdir: Path,
    jobname: str,
    artifacts: list[Path],
    backends: list[str],
    fatal: list[str],
) -> None:
    # ── 文献：BibTeX / Biber；内嵌 thebibliography 无需 .bbl ──
    if not info.bib_engine:
        if info.embedded:
            backends.append(_("thebibliography（内嵌文献表，无需 .bbl）"))
        return

    backends.append(info.bib_engine)
    bbl = locate_build_file(auxdir, build_root, f"{jobname}.bbl")
    if bbl is None:
        fatal.append(f"{jobname}.bbl")
    else:
        artifacts.append(bbl)

    for name in info.bib_names:
        bib = resolve_data_file(build_root, auxdir, name, ".bib")
        if bib is not None:
            artifacts.append(bib)
        else:
            fatal.append(f"{name}.bib")

    if info.bib_engine == "bibtex":
        for style in BIBTEX_STYLE_PATTERN.findall(aux_content):
            bst = resolve_data_file(build_root, auxdir, style.strip(), ".bst")
            if bst is not None:
                artifacts.append(bst)


def _collect_bib2gls(
    info: _EmBackends,
    bcf_content: str,
    build_root: Path,
    auxdir: Path,
    artifacts: list[Path],
    backends: list[str],
) -> None:
    # ── bib2gls：独立于文献引擎；.glstex 与其术语资源一并携带 ──
    if not info.bib2gls:
        return
    backends.append("bib2gls")
    for base in (auxdir, build_root):
        if base.is_dir():
            artifacts.extend(p.resolve() for p in base.glob("*.glstex"))
    for name in [x.strip() for x in BIBER_BIB_PATTERN.findall(bcf_content) if x.strip()]:
        bib = resolve_data_file(build_root, auxdir, name, ".bib")
        if bib is not None:
            artifacts.append(bib)


def _collect_nomencl(
    auxdir: Path,
    build_root: Path,
    jobname: str,
    artifacts: list[Path],
    backends: list[str],
    fatal: list[str],
) -> None:
    # ── nomencl：.nlo / .nls / .ilg 三件套，缺一即阻断 ──
    nlo = locate_build_file(auxdir, build_root, f"{jobname}.nlo")
    if nlo is None:
        return
    backends.append("nomencl")
    artifacts.append(nlo)
    for ext in (".nls", ".ilg"):
        produced = locate_build_file(auxdir, build_root, f"{jobname}{ext}")
        if produced is not None:
            artifacts.append(produced)
        else:
            fatal.append(f"{jobname}{ext}")


def _collect_indexes(
    auxdir: Path,
    build_root: Path,
    jobname: str,
    artifacts: list[Path],
    backends: list[str],
    fatal: list[str],
    optional: list[str],
) -> None:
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
            produced = locate_build_file(auxdir, build_root, f"{stem}{ext}")
            if produced is not None:
                artifacts.append(produced)
            elif optional_flag:
                optional.append(f"{stem}{ext}")
            else:
                fatal.append(f"{stem}{ext}")


def _collect_glossaries(
    info: _EmBackends,
    aux_content: str,
    log_content: str,
    auxdir: Path,
    build_root: Path,
    jobname: str,
    artifacts: list[Path],
    backends: list[str],
    fatal: list[str],
    optional: list[str],
) -> None:
    # ── glossaries / glossaries-extra（bib2gls 分支已在文献段处理）──
    if info.bib2gls:
        return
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
            produced = locate_build_file(auxdir, build_root, f"{jobname}.{ext}")
            if produced is not None:
                artifacts.append(produced)
            elif optional_flag:
                optional.append(f"{jobname}.{ext}")
            else:
                fatal.append(f"{jobname}.{ext}")


def em_classify(flat: str, is_main: bool) -> tuple[str, str, str, int]:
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
    elif suffix in EM_OFFICIAL_INDEX_SUFFIXES:
        purpose = _("符号表/索引产物（官方指南列举）")
        rank = 2
    elif suffix in EM_INDEX_ARTIFACT_SUFFIXES:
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


def em_order_entries(entries: list[EmEntry], project_name: str) -> list[EmEntry]:
    def rank(entry: EmEntry) -> tuple[int, str]:
        return (entry.purpose_rank, entry.flat)

    ordered = sorted(entries, key=rank)
    for index, entry in enumerate(ordered, 1):
        entry.order = index
    return ordered
