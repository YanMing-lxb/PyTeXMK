"""子项目条目合并与 ``[subprojects]`` 写回。"""

import logging
from pathlib import Path
from typing import Any

from pytexmk.base.i18n import set_language
from pytexmk.config.rc import (
    SUBPROJECTS_HEADER_RE,
    build_block,
    collect_entries,
    path_key,
    read_section,
)
from pytexmk.io.file_ops import atomic_write_text

from .subproject_scan import SubprojectEntry, dir_has_compilable_main

_ = set_language("subproject")
logger = logging.getLogger(__name__)



def _resolve_existing_entry(
    root: Path,
    item: dict[str, Any],
    by_label: dict[str, SubprojectEntry],
) -> tuple[str, str, SubprojectEntry | None]:
    """解析手写条目的标签与实际路径；标签冲突时保留手写路径。"""
    name = item["name"]
    disc = by_label.get(name)
    if disc is not None:
        path = disc.rel
        if path_key(root, item["path"]) != path_key(root, disc.rel):
            logger.warning(
                _("子项目标签 %(name)s 与扫描结果路径冲突，保留手写别名: ")
                % {"name": name}
                + item["path"]
            )
        return name, path, disc
    return name, item["path"], None


def _manual_entry_record(
    root: Path,
    item: dict[str, Any],
    name: str,
    path: str,
    disc: SubprojectEntry | None,
    by_rel: dict[str, SubprojectEntry],
) -> dict[str, Any] | None:
    """把仍有效的手写条目升级为写回记录；路径失效时返回 ``None``。"""
    disc_rel = by_rel.get(path)
    target = root / path
    tex_candidate = root / f"{path}.tex"
    valid = (
        disc_rel is not None
        or target.is_file()
        or tex_candidate.is_file()
        or (target.is_dir() and dir_has_compilable_main(target))
    )
    if not valid:
        return None

    main = item.get("main")
    ambiguous = False
    candidates: list[str] = []
    if disc_rel is not None:
        main = main or disc_rel.main
        ambiguous = disc_rel.ambiguous
        candidates = list(disc_rel.candidates)
    return {
        **item,
        "path": path,
        "main": main,
        "ambiguous": ambiguous,
        "candidates": candidates,
        "manual": True,
    }


def _merge_manual_entries(
    root: Path, entries: list[SubprojectEntry], existing: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """合并扫描结果与现有条目：保留手写条目与原有次序，新条目追加在末尾。

    规则：
    * 同名条目以本次扫描路径为准，但保留原行位置与键写法；
    * 不同名的手写别名优先保留，即使它指向的目录也被自动扫描到；
    * 同一路径只保留最先出现的一条，避免 `-ap` 把同一项目编译两次；
    * 路径失效的旧条目自然淘汰；
    * 手写条目附带扫描得到的主文件 stem / 候选清单，便于一次升级为内联表。

    返回 ``(merged, stats)``，stats 含 ``kept_manual / added_auto / dropped`` 计数。
    """
    by_label: dict[str, SubprojectEntry] = {entry.label: entry for entry in entries}
    by_rel: dict[str, SubprojectEntry] = {entry.rel: entry for entry in entries}
    merged: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    seen_paths: set[Path] = set()
    kept_manual = 0
    dropped = 0
    dropped_entries: list[tuple[str, str]] = []

    for item in existing:
        name, path, disc = _resolve_existing_entry(root, item, by_label)
        key = path_key(root, path)
        if name in seen_names or key in seen_paths:
            continue
        record = _manual_entry_record(root, item, name, path, disc, by_rel)
        if record is None:
            dropped += 1
            dropped_entries.append((name, path))
            continue
        seen_names.add(name)
        seen_paths.add(key)
        kept_manual += 1
        merged.append(record)

    added_auto = 0
    for entry in entries:
        key = path_key(root, entry.rel)
        if entry.label in seen_names or key in seen_paths:
            continue
        seen_names.add(entry.label)
        seen_paths.add(key)
        added_auto += 1
        merged.append(
            {
                "name": entry.label,
                "path": entry.rel,
                "main": entry.main,
                "ambiguous": entry.ambiguous,
                "candidates": list(entry.candidates),
                "orig_path": entry.rel,
                "raw_key": None,
                "raw_line": None,
                "comment": "",
                "manual": False,
            }
        )
    stats = {
        "kept_manual": kept_manual,
        "added_auto": added_auto,
        "dropped": dropped,
        "dropped_entries": dropped_entries,
    }
    return merged, stats


def merge_entries(
    root: Path, entries: list[SubprojectEntry], existing: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """对外暴露的合并入口：返回写回条目清单与保留/新增/淘汰计数。"""
    return _merge_manual_entries(root, entries, existing)


def write_subprojects_to_rc(
    rc_path: Path,
    entries: list[SubprojectEntry],
    *,
    merged: list[dict[str, Any]] | None = None,
) -> bool:
    """更新根 .pytexmkrc 的 `[subprojects]` 段（由 `-ls` 调用）。

    与旧实现的关键差别：
    * 保留仍指向真实路径的手写别名，不再整段清空重排；
    * 保留手写条目与自动条目的原有次序，`-ap` 不会因为一次同步换编译顺序；
    * 路径没变的条目原样保留整行（`alias = "x"` 不会变成 `"alias" = "x"`）；
    * 段内注释保留，只替换工具自己的托管表头；
    * 识别到主文件的条目以行内表 ``{ path = "...", main = "..." }`` 持久化。

    rc 不存在时返回 False（不写盘）。
    """
    if not rc_path.exists():
        return False
    lines, header_idx, end = read_section(rc_path)
    section_lines = [] if header_idx is None else lines[header_idx + 1 : end]
    if merged is None:
        existing = collect_entries(section_lines)
        merged, _stats = _merge_manual_entries(rc_path.parent, entries, existing)
    header_comment = ""
    if header_idx is not None:
        match = SUBPROJECTS_HEADER_RE.match(lines[header_idx].rstrip("\r\n"))
        if match and match.group(1):
            header_comment = match.group(1)
    block = build_block(merged, section_lines, header_comment=header_comment)
    # 段与下一个表之间留一个空行；第二次同步会从旧段原样保留这个空行，
    # 这里只在“旧段末尾没有空行且后面紧跟表头”时补一次，保持幂等。
    if (
        end < len(lines)
        and block
        and block[-1].strip()
        and lines[end].strip().startswith("[")
    ):
        block.append("\n")

    if header_idx is None:
        if lines and not lines[-1].endswith("\n"):
            lines.append("\n")
        lines.append("\n")
        lines.extend(block)
    else:
        lines[header_idx:end] = block

    try:
        atomic_write_text(rc_path, "".join(lines))
    except OSError as exc:
        # 没有权限、目标被占用、只读属性等：让调用方按"写回失败"处理，
        # 不能把 OSError 直接抛成 CLI traceback。
        logger.error(_("写入子项目清单失败: ") + str(exc))
        return False
    return True
