"""EM 候选扫描：静态引用解析、平铺映射与文件名合法性检查。"""

import re
from pathlib import Path

from ...base.i18n import set_language
from ...io.texfiles import graphics_path_items, mask_tex_noncode, matching_brace
from .collect import fls_files
from .em import EM_KNOWN_SUFFIXES, EmPackError

_ = set_language("submission")


_INVALID_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"COM{i}" for i in range(1, 10)
} | {f"LPT{i}" for i in range(1, 10)}


REF_COMMAND_RE = re.compile(
    r"\\(?P<cmd>input|include|includegraphics|bibliography|addbibresource|bibliographystyle)\*?"
    r"(?:\[[^\]]*\])?\{(?P<arg>[^}]*)\}"
)


GRAPHICSPATH_CMD_RE = re.compile(r"\\graphicspath(?![A-Za-z])\s*")


DYNAMIC_TOKEN_RE = re.compile(r"[\\#$]")


CMD_SUFFIXES: dict[str, tuple[str, ...]] = {
    "input": (".tex",),
    "include": (".tex",),
    "includegraphics": (".png", ".jpg", ".jpeg", ".eps", ".pdf", ".svg", ".tif", ".tiff", ".gif"),
    "bibliography": (".bib",),
    "addbibresource": (".bib",),
    "bibliographystyle": (".bst",),
}


def invalid_flat_name(name: str) -> str | None:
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


def rel_posix(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.name


def em_dedupe(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for path in paths:
        key = path.resolve()
        if key not in seen:
            seen.add(key)
            out.append(path)
    return out


def em_candidates(root: Path, fls: Path, extra_files: list[str] | None) -> list[Path]:
    """按已校验过的 ``.fls`` 收集 EM 候选；``.fls`` 硬前置在调用方完成。"""
    return _em_merge_extra(root, fls_files(root, fls), extra_files)


def _em_merge_extra(root: Path, candidates: list[Path], extra_files: list[str] | None) -> list[Path]:
    merged = list(candidates)
    seen = {p.resolve() for p in merged}
    for raw in extra_files or []:
        candidate = (root / raw).resolve()
        if candidate.is_file() and candidate not in seen:
            seen.add(candidate)
            merged.append(candidate)
    return merged


def graphics_prefixes(tex_dir: Path, text: str) -> list[Path]:
    """解析 ``\\graphicspath`` 声明的插图前缀；返回当前目录在前、项目根兜底。"""
    prefixes: list[Path] = [tex_dir]
    masked = mask_tex_noncode(text)
    for match in GRAPHICSPATH_CMD_RE.finditer(masked):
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
            if chunk and not DYNAMIC_TOKEN_RE.search(chunk):
                prefixes.append((tex_dir / chunk).resolve())
    return prefixes


def resolve_ref_token(
    root: Path, tex_dir: Path, prefixes: list[Path], token: str, cmd: str
) -> Path | None:
    """按命令类型在各前缀目录与项目根下解析引用，省略扩展名时补全候选后缀。"""
    suffixes = CMD_SUFFIXES.get(cmd, ())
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


def em_scan_static(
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
        prefixes = graphics_prefixes(tex.parent, text)
        for match in REF_COMMAND_RE.finditer(masked):
            cmd = match.group("cmd")
            for token in match.group("arg").split(","):
                token = token.strip()
                if not token or DYNAMIC_TOKEN_RE.search(token):
                    continue
                resolved = resolve_ref_token(root, tex.parent, prefixes, token, cmd)
                if resolved is None:
                    continue
                if resolved not in seen:
                    seen[resolved] = rel_posix(root, resolved)
                    extra.append(resolved)
                    if resolved.suffix.lower() == ".tex":
                        queue.append(resolved)
    return extra, seen


def em_flatten(
    root: Path, sources: list[Path]
) -> tuple[dict[Path, str], list[str]]:
    """把项目内路径映射成 ZIP 根层级的平铺文件名；返回映射与告警。

    同名 / 大小写重名先用父目录主干前缀消歧，再加祖父目录；终检仍冲突则
    抛 ``EmPackError`` 阻断，避免暂存时后写覆盖先写。
    """
    rels, warnings = _relative_sources(root, sources)
    flat = {resolved: rel.name for resolved, rel in rels}
    _disambiguate_flat(flat, rels)

    collisions = _find_collisions(flat, rels)
    if collisions:
        raise EmPackError(_("平铺文件名冲突，无法自动消歧"), missing=collisions)

    blocked = _validate_flat(flat, rels, warnings)
    if blocked:
        # 非法字符 / 保留名落盘前阻断：不自动清洗改名，由作者改文件名后重新打包。
        raise EmPackError(
            _("文件名非法或为系统保留名，未自动改名"), missing=blocked
        )
    return flat, warnings


def _relative_sources(
    root: Path, sources: list[Path]
) -> tuple[list[tuple[Path, Path]], list[str]]:
    rels: list[tuple[Path, Path]] = []
    warnings: list[str] = []
    for source in sources:
        try:
            rel = source.resolve().relative_to(root.resolve())
        except (OSError, ValueError):
            warnings.append(_("文件不在项目目录内，已跳过: ") + str(source))
            continue
        rels.append((source.resolve(), rel))
    return rels, warnings


def _disambiguate_flat(flat: dict[Path, str], rels: list[tuple[Path, Path]]) -> None:
    """同名 / 大小写冲突：父目录前缀消歧；仍冲突再加一级父目录主干。"""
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


def _find_collisions(flat: dict[Path, str], rels: list[tuple[Path, Path]]) -> list[str]:
    collisions: list[str] = []
    for names in _lower_groups(flat).values():
        if len(names) > 1:
            rels_of = [next(r for s, r in rels if s == resolved).as_posix() for resolved in names]
            collisions.append(" / ".join(rels_of))
    return collisions


def _validate_flat(
    flat: dict[Path, str], rels: list[tuple[Path, Path]], warnings: list[str]
) -> list[str]:
    blocked: list[str] = []
    for resolved, name in flat.items():
        rel = next(r for s, r in rels if s == resolved)
        reason = invalid_flat_name(name)
        if reason is not None:
            blocked.append(f"{rel.as_posix()} → {name}（{reason}）")
            continue
        if Path(name).suffix.lower() not in EM_KNOWN_SUFFIXES:
            warnings.append(
                _("扩展名 %(s)s 不在 EM 常用清单内，上传前请核对期刊是否允许: ")
                % {"s": Path(name).suffix} + rel.as_posix()
            )
    return blocked


def _lower_groups(flat: dict[Path, str]) -> dict[str, list[Path]]:
    groups: dict[str, list[Path]] = {}
    for resolved, name in flat.items():
        groups.setdefault(name.lower(), []).append(resolved)
    return groups
