"""Editorial Manager 平铺包：静态依赖扫描、平铺改名、TeX 路径改写、上传指南。"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from ...base.i18n import set_language
from ...io.texfiles import graphics_path_items, mask_tex_noncode, matching_brace
from .. import indextools as det_indextools
from .collect import _fls_files, _locate_build_file, _resolve_data_file
from .verify import EmValidation

_ = set_language("submission")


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


EM_PRESET = "em"


EM_FIGURE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".eps", ".pdf", ".svg", ".tif", ".tiff", ".gif"}
)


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


_REF_COMMAND_RE = re.compile(
    r"\\(?P<cmd>input|include|includegraphics|bibliography|addbibresource|bibliographystyle)\*?"
    r"(?:\[[^\]]*\])?\{(?P<arg>[^}]*)\}"
)


_GRAPHICSPATH_CMD_RE = re.compile(r"\\graphicspath(?![A-Za-z])\s*")


_DYNAMIC_TOKEN_RE = re.compile(r"[\\#$]")


_CMD_SUFFIXES: dict[str, tuple[str, ...]] = {
    "input": (".tex",),
    "include": (".tex",),
    "includegraphics": (".png", ".jpg", ".jpeg", ".eps", ".pdf", ".svg", ".tif", ".tiff", ".gif"),
    "bibliography": (".bib",),
    "addbibresource": (".bib",),
    "bibliographystyle": (".bst",),
}


_EM_OFFICIAL_SUFFIXES = EM_FIGURE_SUFFIXES | {
    ".tex", ".bib", ".bbl", ".bst", ".cls", ".clo", ".sty", ".cfg", ".def",
    ".bbx", ".cbx", ".lbx", ".nlo", ".nls", ".ilg",
}


_EM_INDEX_ARTIFACT_SUFFIXES = {
    ".idx", ".ind", ".glo", ".gls", ".glg",
    ".alg", ".acn", ".acr", ".glstex",
}


_EM_OFFICIAL_INDEX_SUFFIXES = {".nlo", ".nls", ".ilg"}


class EmPackError(Exception):
    """EM 打包阻断：冲突 / 非法名 / 动态路径无法解析 / 必备产物缺失。"""

    def __init__(self, message: str, *, task: str = "", missing: list[str] | None = None):
        super().__init__(message)
        self.task = task
        self.missing = missing or []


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
    from .. import detector as det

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
    from .. import detector as det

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
