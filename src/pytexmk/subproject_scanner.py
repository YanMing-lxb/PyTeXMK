"""结构化子项目发现与写回：扫描主 .tex、构造清单并合并 [subprojects] 段。"""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich.text import Text

from pytexmk.base.console import console
from pytexmk.base.i18n import set_language
from pytexmk.base.messages import panel_kv, panel_rule, print_message
from pytexmk.io.file_ops import atomic_write_text
from pytexmk.io.layout import EXCLUDED_DIRS, GENERATED_DIRS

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
_MANAGED_HEADER = "# 子项目清单（由 pytexmk -ls 维护）：标签 = 相对路径\n"
_MANAGED_HEADER_PREFIX = "# 子项目清单（由 pytexmk"
#: TOML 裸键允许的字符；中文/含斜杠的别名必须加引号。
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
#: `[subprojects]` 表头允许行尾注释，避免同步时另起一个重名表。
_SUBPROJECTS_HEADER_RE = re.compile(r"^\s*\[subprojects\]\s*(#.*)?$")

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

    is_main = b"\\documentclass" in raw or b"\\begin{document}" in raw
    magic: Path | None = None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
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
    """字节级判定某 .tex 是否为主文件：前 16KB 内命中 \\documentclass 或 \\begin{document}。

    实践中 \\documentclass 不会出现在注释里，故无需跳过注释/空行。
    任何读取错误（OSError / UnicodeDecodeError / 空文件）均返回 False，不抛异常。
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


def _dir_has_compilable_main(base: Path) -> bool:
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
        if not leaf or not _BARE_KEY_RE.fullmatch(leaf):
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
    depth, exclude_names = _scan_settings(config)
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


def _scan_settings(config: dict[str, Any]) -> tuple[int, set[str]]:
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
    return None


def _escape_toml(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _unquote_toml(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return token


def _format_key(name: str) -> str:
    """只给 TOML 裸键不接受的别名加引号（`alias` 保持 `alias`，不再变 `"alias"`）。"""
    return name if _BARE_KEY_RE.fullmatch(name) else f'"{_escape_toml(name)}"'


def _format_entry(
    name: str, path: str, raw_key: str | None = None, comment: str = ""
) -> str:
    key = raw_key or _format_key(name)
    line = f'{key} = "{_escape_toml(path)}"'
    if comment:
        line += "  " + comment
    return line + "\n"


def _format_inline_entry(
    name: str,
    path: str,
    main: str | None,
    raw_key: str | None = None,
    comment: str = "",
) -> str:
    """内联表写法：``键 = { path = "...", main = "..." }``；无 main 时省略该字段。"""
    key = raw_key or _format_key(name)
    body = f'path = "{_escape_toml(path)}"'
    if main:
        body += f', main = "{_escape_toml(main)}"'
    line = f"{key} = {{ {body} }}"
    if comment:
        line += "  " + comment
    return line + "\n"


def _split_toml_comment(raw: str) -> tuple[str, str]:
    """拆出行尾注释：引号内的 ``#`` 不算注释，返回 ``(正文, #注释)``。"""
    body = raw.rstrip("\r\n")
    in_quote = False
    escaped = False
    for index, char in enumerate(body):
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_quote:
            escaped = True
            continue
        if char == '"':
            in_quote = not in_quote
            continue
        if char == "#" and not in_quote:
            return body[:index], body[index:]
    return body, ""


def _split_key_value(text: str) -> tuple[str, str] | None:
    """在引号外找第一个 ``=``，避免把别名里的等号当成赋值符。"""
    in_quote = False
    escaped = False
    for index, char in enumerate(text):
        if escaped:
            escaped = False
            continue
        if char == "\\" and in_quote:
            escaped = True
            continue
        if char == '"':
            in_quote = not in_quote
            continue
        if char == "=" and not in_quote:
            return text[:index], text[index + 1 :]
    return None


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    """按顶层分隔符切分（引号/转义内的分隔符不参与切分）。"""
    parts: list[str] = []
    buf: list[str] = []
    in_quote = False
    escaped = False
    for char in text:
        if escaped:
            buf.append(char)
            escaped = False
            continue
        if char == "\\" and in_quote:
            buf.append(char)
            escaped = True
            continue
        if char == '"':
            in_quote = not in_quote
            buf.append(char)
            continue
        if char == sep and not in_quote:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(char)
    parts.append("".join(buf))
    return [part.strip() for part in parts if part.strip()]


def _parse_inline_table(value: str) -> dict[str, str] | None:
    """解析内联表 ``{ path = "...", main = "..." }``；非内联表返回 None。"""
    value = value.strip()
    if not (value.startswith("{") and value.endswith("}")):
        return None
    out: dict[str, str] = {}
    for part in _split_top_level(value[1:-1]):
        eq = part.find("=")
        if eq <= 0:
            continue
        key = part[:eq].strip()
        out[key] = _unquote_toml(part[eq + 1 :].strip())
    return out


def _parse_entry(raw: str) -> tuple[str, str | None, str | None, str, str] | None:
    """解析 `[subprojects]` 里的一行条目；注释/空行/表头返回 None。

    支持两种写法：扁平行 ``键 = "路径"`` 与内联表
    ``键 = { path = "...", main = "..." }``。返回
    ``(名称, 路径, main, 原始键写法, 行尾注释)``。行尾注释单独保存，路径没变时
    仍整行原样写回；路径变了也不丢用户注释。
    """
    body, comment = _split_toml_comment(raw)
    line = body.strip()
    if not line or line.startswith(("#", ";")) or "=" not in line:
        return None
    pair = _split_key_value(line)
    if pair is None:
        return None
    key_part, value_part = pair
    raw_key = key_part.strip()
    if not raw_key:
        return None
    name = _unquote_toml(raw_key)
    if not name:
        return None
    inline = _parse_inline_table(value_part)
    if inline is not None:
        path = inline.get("path") or inline.get("root") or inline.get("dir")
        main = inline.get("main")
        return name, path or None, main or None, raw_key, comment
    path = _unquote_toml(value_part.strip())
    if not path:
        return None
    return name, path, None, raw_key, comment


def _read_section(rc_path: Path) -> tuple[list[str], int | None, int]:
    """读出整个文件的行，以及 `[subprojects]` 段的起止下标。"""
    lines = rc_path.read_text(encoding="utf-8").splitlines(keepends=True)
    header_idx = None
    for i, line in enumerate(lines):
        if _SUBPROJECTS_HEADER_RE.match(line.rstrip("\r\n")):
            header_idx = i
            break
    if header_idx is None:
        return lines, None, len(lines)

    end = len(lines)
    for i in range(header_idx + 1, len(lines)):
        if lines[i].strip().startswith("["):
            end = i
            break
    return lines, header_idx, end


def _collect_entries(section_lines: list[str]) -> list[dict[str, Any]]:
    """按出现次序收集段内条目，保留原始行与原始键写法。"""
    result: list[dict[str, Any]] = []
    for index, raw in enumerate(section_lines):
        parsed = _parse_entry(raw)
        if parsed is None:
            continue
        name, path, main, raw_key, comment = parsed
        if not path:
            continue
        result.append(
            {
                "name": name,
                "path": path,
                "main": main,
                "orig_path": path,
                "raw_key": raw_key,
                "raw_line": raw,
                "comment": comment,
                "index": index,
            }
        )
    return result


def _path_key(root: Path, path: str) -> Path:
    """把配置里的相对路径归一化为可比较的绝对路径。

    仅用于去重，不改变写回文本：`./chap1`、`chap1/` 与扫描得到的 `chap1`
    必须视为同一目录，否则会同时保留两条、让 `-ap` 编译两次。
    """
    candidate = root / path
    try:
        return candidate.resolve()
    except OSError, RuntimeError:
        return candidate.absolute()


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
        name = item["name"]
        disc = by_label.get(name)
        if disc is not None:
            path = disc.rel
            if _path_key(root, item["path"]) != _path_key(root, disc.rel):
                logger.warning(
                    _("子项目标签 %(name)s 与扫描结果路径冲突，保留手写别名: ")
                    % {"name": name}
                    + item["path"]
                )
        else:
            path = item["path"]
        key = _path_key(root, path)
        if name in seen_names or key in seen_paths:
            continue

        disc_rel = by_rel.get(path)
        target = root / path
        tex_candidate = root / f"{path}.tex"
        valid = (
            disc_rel is not None
            or target.is_file()
            or tex_candidate.is_file()
            or (target.is_dir() and _dir_has_compilable_main(target))
        )
        if not valid:
            dropped += 1
            dropped_entries.append((name, path))
            continue

        main = item.get("main")
        ambiguous = False
        candidates: list[str] = []
        if disc_rel is not None:
            main = main or disc_rel.main
            ambiguous = disc_rel.ambiguous
            candidates = list(disc_rel.candidates)

        seen_names.add(name)
        seen_paths.add(key)
        kept_manual += 1
        merged.append(
            {
                **item,
                "path": path,
                "main": main,
                "ambiguous": ambiguous,
                "candidates": candidates,
                "manual": True,
            }
        )

    added_auto = 0
    for entry in entries:
        key = _path_key(root, entry.rel)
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


def _render_entry(item: dict[str, Any]) -> str:
    """路径没变且无需写 main 字段时原样保留手写行；需要持久化 main 时升级为内联表。"""
    raw_line = item.get("raw_line")
    if raw_line and item["path"] == item["orig_path"] and not item.get("main"):
        return raw_line if raw_line.endswith("\n") else raw_line + "\n"
    if item.get("main"):
        return _format_inline_entry(
            item["name"],
            item["path"],
            item["main"],
            item.get("raw_key"),
            item.get("comment", ""),
        )
    return _format_entry(
        item["name"], item["path"], item.get("raw_key"), item.get("comment", "")
    )


def _build_block(
    merged: list[dict[str, Any]],
    section_lines: list[str],
    header_comment: str = "",
) -> list[str]:
    """重建 `[subprojects]` 段：旧注释保留，旧条目按原次序写回，新条目追加。"""
    header = "[subprojects]"
    if header_comment:
        header += "  " + header_comment
    block = [header + "\n", _MANAGED_HEADER]
    kept_by_index = {
        item["index"]: item for item in merged if item.get("index") is not None
    }
    for index, raw in enumerate(section_lines):
        stripped = raw.strip()
        if stripped.startswith(_MANAGED_HEADER_PREFIX):
            continue
        item = kept_by_index.get(index)
        if item is not None:
            block.append(_render_entry(item))
            continue
        if _parse_entry(raw) is not None:
            continue  # 已失效/重复的旧条目
        block.append(raw if raw.endswith("\n") else raw + "\n")
    for item in merged:
        if item.get("index") is None:
            block.append(_render_entry(item))
    return block


def load_existing_entries(rc_path: Path) -> list[dict[str, Any]]:
    """读取 rc 现有 `[subprojects]` 条目（供面板统计与合并复用）。"""
    if not rc_path.exists():
        return []
    lines, header_idx, end = _read_section(rc_path)
    if header_idx is None:
        return []
    return _collect_entries(lines[header_idx + 1 : end])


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
    lines, header_idx, end = _read_section(rc_path)
    section_lines = [] if header_idx is None else lines[header_idx + 1 : end]
    if merged is None:
        existing = _collect_entries(section_lines)
        merged, _stats = _merge_manual_entries(rc_path.parent, entries, existing)
    header_comment = ""
    if header_idx is not None:
        match = _SUBPROJECTS_HEADER_RE.match(lines[header_idx].rstrip("\r\n"))
        if match and match.group(1):
            header_comment = match.group(1)
    block = _build_block(merged, section_lines, header_comment=header_comment)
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


def _panel_fields(item: Any) -> tuple[str, str, str | None, bool, list[str], bool]:
    """把 SubprojectEntry / 合并 dict / 旧二元组归一化为面板展示字段。"""
    if isinstance(item, SubprojectEntry):
        return item.label, item.rel, item.main, item.ambiguous, list(item.candidates), item.manual
    if isinstance(item, dict):
        return (
            item.get("name") or "",
            item.get("path") or "",
            item.get("main"),
            bool(item.get("ambiguous")),
            list(item.get("candidates") or []),
            bool(item.get("manual")),
        )
    return item[0], item[1], None, False, [], False


def _relative_display(path: Path, root: Path | None) -> str:
    """面板里路径按项目根相对显示（原生分隔符）；根缺失或路径不在项目内时退回原样。"""
    if root is not None:
        try:
            return str(path.resolve().relative_to(root.resolve()))
        except (OSError, ValueError):
            pass
    return str(path)


def print_subproject_panel(
    entries: list[Any],
    *,
    config: dict[str, Any] | None = None,
    stats: dict[str, int] | None = None,
    rc_path: Path | None = None,
    root: Path | None = None,
) -> None:
    """参照投稿包面板风格打印子项目清单：横幅 + KV 汇总 + 逐条标签/路径/主文件。

    条目行带状态徽标：手写保留 / 歧义 / 无主文件 / 自动新增；汇总区给出
    自动新增、手写保留、失效淘汰计数与相对路径的 rc 文件位置。
    """
    print_message(_("子项目清单已扫描"), "additional")

    panel_kv(_("子项目数量"), str(len(entries)))
    if config is not None:
        depth, _exclude = _scan_settings(config)
        panel_kv(_("扫描深度"), str(depth))
    ambiguous = [item for item in entries if _panel_fields(item)[3]]
    if ambiguous:
        panel_kv(_("歧义主文件"), str(len(ambiguous)), value_style="yellow")
    if stats:
        panel_kv(_("自动新增"), str(stats.get("added_auto", 0)))
        panel_kv(_("手写保留"), str(stats.get("kept_manual", 0)))
        dropped = stats.get("dropped", 0)
        if dropped:
            panel_kv(_("失效淘汰"), str(dropped), value_style="yellow")
    if rc_path is not None:
        panel_kv(_("配置文件"), _relative_display(rc_path, root))

    for item in entries:
        label, rel, main, ambiguous, _candidates, manual = _panel_fields(item)
        badges: list[tuple[str, str]] = []
        if manual:
            badges.append((_("保留"), "cyan"))
        else:
            badges.append((_("自动"), "green"))
        if main:
            main_display = f"{main}.tex"
            value_style = "yellow" if ambiguous else ""
        else:
            main_display = _("未识别主文件")
            value_style = "yellow"
            badges.append((_("无主文件"), "yellow"))
        if ambiguous:
            badges.append((_("歧义"), "yellow"))

        value = Text()
        value.append(f"{str(Path(rel))}  ·  {main_display}", style=value_style or None)
        for badge_text, badge_style in badges:
            value.append("  ")
            value.append(badge_text, style=badge_style)
        panel_kv(label, value)

    console.print()
    panel_rule("=", style="white")
    compilable = [item for item in entries if _panel_fields(item)[2]]
    if compilable:
        first_label = _panel_fields(compilable[0])[0]
        console.print(_("编译示例: pytexmk -s %(label)s") % {"label": first_label})

    dropped_entries = (stats or {}).get("dropped_entries") or []
    if dropped_entries:
        items = ", ".join(f"{name} ({path})" for name, path in dropped_entries)
        console.print(
            _("已清理 %(n)s 个无效子项目别名: %(items)s")
            % {"n": len(dropped_entries), "items": items},
            style="yellow",
        )
