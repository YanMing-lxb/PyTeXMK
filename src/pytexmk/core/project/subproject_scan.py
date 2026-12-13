"""结构化子项目发现：扫描主 .tex、分配标签并构造条目清单。"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pytexmk.base.i18n import set_language
from pytexmk.config.rc import (
    BARE_KEY_RE,
)
from pytexmk.io.layout import EXCLUDED_DIRS, GENERATED_DIRS
from pytexmk.io.texfiles import mask_tex_noncode

_ = set_language("subproject")
logger = logging.getLogger(__name__)

#: `% !TEX root = <file>` 魔法注释（前 50 行内命中，与 tex_project 同款正则）。
_MAGIC_ROOT_RE = re.compile(
    r"(?<!\\)%(?:\s*)!TEX root(?:\s*)=(?:\s*)(.*?)(?=\s|%|$)", re.IGNORECASE
)

# 一定会排除的目录名（含所有 `.` 开头目录）：VCS/虚拟环境 + 编译产物 + 素材目录
DEFAULT_EXCLUDE_DIRS = (
    EXCLUDED_DIRS
    | GENERATED_DIRS
    | {
        "temp", "tmp", "Pictures", "figures", "images",
        "assets", "RawData", "data", "schema",
        "renv", "packrat",
    }
)

#: 托管段里由工具维护的表头。`-ls` 会写回本段并更新该表头。
#: TOML 裸键允许的字符；中文/含斜杠的别名必须加引号。
#: `[subprojects]` 表头允许行尾注释，避免同步时另起一个重名表。

#: 扫描器只读文件头：主文件判定与 magic root 共用同一次读取。
_HEADER_BYTES = 16 * 1024


def _read_header(tex: Path) -> tuple[Path | None, bool]:
    """一次读取文件头，返回 ``(magic root, 是否主文件)``。

    旧实现先 ``has_magic`` 读 16KB，再 ``_read_magic_root`` 逐行读一次；同一
    文件在扫描与主文件识别阶段会被读 2–3 次。这里合并成一次读取，并用缓存
    让 ``_subproject_rel`` 与 ``_detect_main`` 共享结果。
    """
    try:
        with tex.open("rb") as f:
            raw = f.read(_HEADER_BYTES)
    except OSError:
        return None, False

    magic: Path | None = None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    # 注释里的 \documentclass / \begin{document} 不能让一个普通章节文件
    # 被误识别成子项目主文件；掩码后再做结构判定。
    masked = mask_tex_noncode(text)
    is_main = "\\documentclass" in masked or "\\begin{document}" in masked
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line_no > 50:
            break
        match = _MAGIC_ROOT_RE.search(line)
        if not match:
            continue
        value = match.group(1).strip()
        if not value:
            break
        try:
            target = (tex.parent / value).resolve()
            target.relative_to(tex.parent.resolve())
        except (OSError, ValueError):
            break
        magic = target if target.is_file() else None
        break
    return magic, is_main


@dataclass
class SubprojectEntry:
    """一个子项目条目：标签、相对路径、解析出的主文件 stem 与状态。

    * ``label``  : `-ls` 分配的调用标签（叶子目录名优先，撞名加父前缀）；
    * ``rel``    : 相对项目根的 POSIX 路径；
    * ``main``   : 目录内主文件 stem（无歧义/单候选时记录；未识别为 None）；
    * ``ambiguous``: 目录内命中多个主 .tex，``main`` 只是排序后的首个候选；
    * ``candidates``: 全部主文件候选 stem（歧义时供面板/告警列出）；
    * ``manual`` : 保留下来的手写别名（写回合并阶段标记）。
    """

    label: str
    rel: str
    main: str | None = None
    ambiguous: bool = False
    candidates: list[str] = field(default_factory=list)
    manual: bool = False


def has_magic(tex: Path) -> bool:
    """判定某 .tex 是否为主文件：前 16KB 的**非注释/非 verbatim** 区域命中
    ``\\documentclass`` 或 ``\\begin{document}``。
    """
    _magic, is_main = _read_header(tex)
    return is_main


def _dynamic_blacklist(root: Path, config: dict[str, Any]) -> set[Path]:
    """根配置实际 outdir/auxdir 的绝对路径黑名单，防止把输出目录扫成子项目。"""
    blacklist: set[Path] = set()
    folder = config.get("folder") or {}
    for key in ("outdir", "auxdir"):
        target = folder.get(key)
        if not target:
            continue
        try:
            resolved = (root / target).resolve()
            resolved.relative_to(root.resolve())
        except TypeError, ValueError:
            continue
        blacklist.add(resolved)
    return blacklist


def _read_magic_root(tex: Path) -> Path | None:
    """读取文件前 50 行的 `% !TEX root`，返回目录内被指向的文件路径；无效返回 None。"""
    magic, _is_main = _read_header(tex)
    return magic


def _detect_main(
    base: Path, filenames: list[str], cache: dict[Path, tuple[Path | None, bool]] | None = None
) -> tuple[str | None, bool, list[str]]:
    """按主文件规则解析目录内主文件。

    候选来源：目录内通过 ``has_magic`` 判定的 .tex，以及被某候选的
    `% !TEX root` 魔法注释指向的同目录文件。返回
    ``(主文件 stem, 是否歧义, 全部候选 stem 排序清单)``；无候选返回 ``(None, False, [])``。
    """
    candidates: set[str] = set()
    base_resolved = base.resolve()
    cache = cache if cache is not None else {}
    for filename in filenames:
        if not filename.lower().endswith(".tex"):
            continue
        tex_path = base / filename
        if tex_path not in cache:
            cache[tex_path] = _read_header(tex_path)
        referenced, is_main = cache[tex_path]
        if referenced is not None:
            try:
                referenced.relative_to(base_resolved)
                candidates.add(referenced.stem)
            except ValueError:
                pass
        if is_main:
            candidates.add(Path(filename).stem)

    ordered = sorted(candidates)
    if not ordered:
        return None, False, []
    return ordered[0], len(ordered) > 1, ordered


def dir_has_compilable_main(base: Path) -> bool:
    """目录直接子级是否存在通过主文件规则判定的 .tex（不递归）。"""
    try:
        filenames = [item.name for item in base.iterdir() if item.is_file()]
    except OSError:
        return False
    main, _ambiguous, _candidates = _detect_main(base, filenames)
    return main is not None


def _assign_labels(entries: list[SubprojectEntry]) -> None:
    """按确定性规则为条目分配标签（就地修改 ``label`` 字段）。

    优先级：
      R1 叶子目录名（叶子名全局唯一时直接使用）；
      R2 叶子名撞名时逐级向上补父目录消歧（``父_叶``、``祖父_父_叶``），
         整组统一取第一个能互相区分的层级，避免前缀深浅不对称；
      R3 叶子名为空/非法裸键时退回相对路径；
      最后兜底：标签仍重复时追加 ``_2/_3`` 序号，保证全局唯一。
    """
    leaf_groups: dict[str, list[SubprojectEntry]] = {}
    for entry in entries:
        leaf_groups.setdefault(Path(entry.rel).name.strip().lower(), []).append(entry)

    used: set[str] = set()

    def _chain_for(entry: SubprojectEntry) -> list[str]:
        parts = Path(entry.rel).parts
        leaf = Path(entry.rel).name.strip()
        if not leaf or not BARE_KEY_RE.fullmatch(leaf):
            return [entry.rel]
        chain = [leaf]
        base = leaf
        for index in range(len(parts) - 2, -1, -1):
            base = f"{parts[index]}_{base}"
            chain.append(base)
        return chain

    for group in leaf_groups.values():
        if len(group) == 1:
            chains = [_chain_for(group[0])]
            chosen_level = 0
        else:
            chains = [_chain_for(entry) for entry in group]
            depth = max(len(chain) for chain in chains)
            chosen_level = depth - 1
            for level in range(depth):
                labels = [
                    chain[level] if level < len(chain) else chain[-1]
                    for chain in chains
                ]
                if len({label.lower() for label in labels}) == len(labels):
                    chosen_level = level
                    break

        for entry, chain in zip(group, chains, strict=False):
            base = chain[chosen_level] if chosen_level < len(chain) else chain[-1]
            label = base
            suffix = 2
            while label.lower() in used:
                label = f"{base}_{suffix}"
                suffix += 1
            used.add(label.lower())
            entry.label = label


def discover_subprojects(root: Path, config: dict[str, Any]) -> list[SubprojectEntry]:
    """按根 [project_scan] 规则扫描子项目，返回按相对路径排序的条目清单。

    判定：目录内存在主 .tex 即为一子项目；命中后不下钻。
    排除：`. 开头`、内置非法目录、根配置 outdir/auxdir 动态黑名单、用户 exclude。
    """
    depth, exclude_names = scan_settings(config)
    dynamic = _dynamic_blacklist(root, config)
    root_resolved = root.resolve()
    found: dict[str, SubprojectEntry] = {}
    header_cache: dict[Path, tuple[Path | None, bool]] = {}

    # 原递归语义映射到 Path.walk(top_down=True) 的 depth（"剩余下钻层数"）：
    # 原实现 walk(start, depth_left) 先 if depth_left<0: return，再遍历子目录并对其
    # 调 _dir_is_subproject，非命中下钻一层（depth_left-1）。目录在父目录那次 walk 里
    # 被检查：父目录 level=L-1 的 walk 传入 depth_left = depth-(L-1)，能枚举 child 当且
    # 仅当 depth-(L-1) >= 0 即 level=L <= depth+1。故 level 1..depth+1 的目录都要被检查
    # 是否子项目（depth 时检查到 level=depth+1）。而下钻仅当 level=L <= depth（walk(level L)
    # 需 depth-L>=0），故 level=depth+1 的目录只检查、不继续下钻到 level=depth+2。
    # 因此：level>depth+1 的目录既不检查也不下钻；level<=depth+1 检查子项目；下钻
    # 不超过 level=depth。
    for base, dirnames, filenames in root.walk(top_down=True):
        level = len(base.relative_to(root).parts)
        # 深度剪枝：level>depth+1 的目录不检查也不再下钻（正常下钻不会到达，兜底）。
        if level > depth + 1:
            dirnames[:] = []
            continue
        # 排除剪枝：原地过滤掉 `. 开头` 及内置/用户 exclude 目录，不再被下钻。
        dirnames[:] = [
            d for d in dirnames if not d.startswith(".") and d.lower() not in exclude_names
        ]
        if not _contained_dir(base, root_resolved, dynamic):
            dirnames[:] = []
            continue
        # 根自身不判为子项目（原实现只判 root 的子孙目录）。
        if level == 0:
            continue
        rel = _subproject_rel(base, root_resolved, filenames, header_cache)
        if rel is not None:
            main, ambiguous, candidates = _detect_main(base, filenames, header_cache)
            found[rel] = SubprojectEntry(
                label=rel,
                rel=rel,
                main=main,
                ambiguous=ambiguous,
                candidates=candidates,
            )
            dirnames[:] = []  # 命中后不下钻
        # 下钻受控：level>depth（即 level==depth+1）的目录已被检查，但不再继续下钻到
        # level=depth+2（超出检查范围）；level<=depth 的普通目录保留 dirnames 继续下钻。
        if level > depth:
            dirnames[:] = []
    entries = sorted(found.values(), key=lambda e: e.rel)
    _assign_labels(entries)
    return entries


def scan_settings(config: dict[str, Any]) -> tuple[int, set[str]]:
    """读取 project_scan.depth / exclude，并规范化为目录名集合。

    ``exclude`` 是在内置排除目录之上**追加**的黑名单；取值只取目录 basename，
    统一转小写以便在大小写不敏感文件系统上匹配。深度钳制到 ``[1, 10]``。
    """
    scan = config.get("project_scan") or {}
    try:
        depth = int(scan.get("depth") or 5)
    except TypeError, ValueError:
        depth = 5
    depth = max(1, min(10, depth))
    user_exclude = scan.get("exclude") or []
    if not isinstance(user_exclude, list):
        user_exclude = []

    exclude_names = {str(d).lower() for d in DEFAULT_EXCLUDE_DIRS}
    for item in user_exclude:
        raw = str(item).strip()
        if not raw:
            continue
        # 兼容 `*Build` / `.*Build` 这类 glob 写法：只取目录名本身。
        name = raw.lstrip("*")
        if "/" in name or "\\" in name:
            logger.warning(_("project_scan.exclude 只接受目录名，已按 basename 处理: ") + raw)
            name = Path(name).name
        name = name.strip().lstrip(".")
        if name:
            exclude_names.add(name.lower())
    return depth, exclude_names


def _contained_dir(base: Path, root: Path, dynamic: set[Path]) -> bool:
    """目录是否仍在 root 内且不在动态 outdir/auxdir 黑名单。"""
    try:
        base_resolved = base.resolve()
        base_resolved.relative_to(root)
    except OSError, ValueError:
        return False
    return base_resolved not in dynamic


def _subproject_rel(
    base: Path,
    root: Path,
    filenames: list[str],
    cache: dict[Path, tuple[Path | None, bool]] | None = None,
) -> str | None:
    """目录内有主 .tex 时返回相对路径，否则返回 None。"""
    for filename in filenames:
        if not filename.lower().endswith(".tex"):
            continue
        tex_path = base / filename
        if cache is not None and tex_path not in cache:
            cache[tex_path] = _read_header(tex_path)
        is_main = cache[tex_path][1] if cache is not None else has_magic(tex_path)
        if is_main:
            return base.relative_to(root).as_posix()
