"""根 `.pytexmkrc` 的 `[subprojects]` 段文本层：保注释的 TOML 子集解析与渲染。

只做「字符串 -> 结构 -> 字符串」，不含合并策略、不碰文件系统写入；
策略（保留手写别名、淘汰失效路径）与写盘在 `core/project/subprojects.py`。
常量与函数对外公开，供 core 层调用。
"""

import re
from pathlib import Path
from typing import Any

from pytexmk.base.i18n import set_language

_ = set_language("subproject")

MANAGED_HEADER = "# 子项目清单（由 pytexmk -ls 维护）：标签 = 相对路径\n"
MANAGED_HEADER_PREFIX = "# 子项目清单（由 pytexmk"
BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
SUBPROJECTS_HEADER_RE = re.compile(r"^\s*\[subprojects\]\s*(#.*)?$")
def escape_toml(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def unquote_toml(token: str) -> str:
    token = token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return token


def format_key(name: str) -> str:
    """只给 TOML 裸键不接受的别名加引号（`alias` 保持 `alias`，不再变 `"alias"`）。"""
    return name if BARE_KEY_RE.fullmatch(name) else f'"{escape_toml(name)}"'


def format_entry(
    name: str, path: str, raw_key: str | None = None, comment: str = ""
) -> str:
    key = raw_key or format_key(name)
    line = f'{key} = "{escape_toml(path)}"'
    if comment:
        line += "  " + comment
    return line + "\n"


def format_inline_entry(
    name: str,
    path: str,
    main: str | None,
    raw_key: str | None = None,
    comment: str = "",
) -> str:
    """内联表写法：``键 = { path = "...", main = "..." }``；无 main 时省略该字段。"""
    key = raw_key or format_key(name)
    body = f'path = "{escape_toml(path)}"'
    if main:
        body += f', main = "{escape_toml(main)}"'
    line = f"{key} = {{ {body} }}"
    if comment:
        line += "  " + comment
    return line + "\n"


def split_toml_comment(raw: str) -> tuple[str, str]:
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


def split_key_value(text: str) -> tuple[str, str] | None:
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


def split_top_level(text: str, sep: str = ",") -> list[str]:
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


def parse_inline_table(value: str) -> dict[str, str] | None:
    """解析内联表 ``{ path = "...", main = "..." }``；非内联表返回 None。"""
    value = value.strip()
    if not (value.startswith("{") and value.endswith("}")):
        return None
    out: dict[str, str] = {}
    for part in split_top_level(value[1:-1]):
        eq = part.find("=")
        if eq <= 0:
            continue
        key = part[:eq].strip()
        out[key] = unquote_toml(part[eq + 1 :].strip())
    return out


def parse_entry(raw: str) -> tuple[str, str | None, str | None, str, str] | None:
    """解析 `[subprojects]` 里的一行条目；注释/空行/表头返回 None。

    支持两种写法：扁平行 ``键 = "路径"`` 与内联表
    ``键 = { path = "...", main = "..." }``。返回
    ``(名称, 路径, main, 原始键写法, 行尾注释)``。行尾注释单独保存，路径没变时
    仍整行原样写回；路径变了也不丢用户注释。
    """
    body, comment = split_toml_comment(raw)
    line = body.strip()
    if not line or line.startswith(("#", ";")) or "=" not in line:
        return None
    pair = split_key_value(line)
    if pair is None:
        return None
    key_part, value_part = pair
    raw_key = key_part.strip()
    if not raw_key:
        return None
    name = unquote_toml(raw_key)
    if not name:
        return None
    inline = parse_inline_table(value_part)
    if inline is not None:
        path = inline.get("path") or inline.get("root") or inline.get("dir")
        main = inline.get("main")
        return name, path or None, main or None, raw_key, comment
    path = unquote_toml(value_part.strip())
    if not path:
        return None
    return name, path, None, raw_key, comment


def read_section(rc_path: Path) -> tuple[list[str], int | None, int]:
    """读出整个文件的行，以及 `[subprojects]` 段的起止下标。"""
    lines = rc_path.read_text(encoding="utf-8").splitlines(keepends=True)
    header_idx = None
    for i, line in enumerate(lines):
        if SUBPROJECTS_HEADER_RE.match(line.rstrip("\r\n")):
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


def collect_entries(section_lines: list[str]) -> list[dict[str, Any]]:
    """按出现次序收集段内条目，保留原始行与原始键写法。"""
    result: list[dict[str, Any]] = []
    for index, raw in enumerate(section_lines):
        parsed = parse_entry(raw)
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


def path_key(root: Path, path: str) -> Path:
    """把配置里的相对路径归一化为可比较的绝对路径。

    仅用于去重，不改变写回文本：`./chap1`、`chap1/` 与扫描得到的 `chap1`
    必须视为同一目录，否则会同时保留两条、让 `-ap` 编译两次。
    """
    candidate = root / path
    try:
        return candidate.resolve()
    except OSError, RuntimeError:
        return candidate.absolute()


def render_entry(item: dict[str, Any]) -> str:
    """路径没变且无需写 main 字段时原样保留手写行；需要持久化 main 时升级为内联表。"""
    raw_line = item.get("raw_line")
    if raw_line and item["path"] == item["orig_path"] and not item.get("main"):
        return raw_line if raw_line.endswith("\n") else raw_line + "\n"
    if item.get("main"):
        return format_inline_entry(
            item["name"],
            item["path"],
            item["main"],
            item.get("raw_key"),
            item.get("comment", ""),
        )
    return format_entry(
        item["name"], item["path"], item.get("raw_key"), item.get("comment", "")
    )


def build_block(
    merged: list[dict[str, Any]],
    section_lines: list[str],
    header_comment: str = "",
) -> list[str]:
    """重建 `[subprojects]` 段：旧注释保留，旧条目按原次序写回，新条目追加。"""
    header = "[subprojects]"
    if header_comment:
        header += "  " + header_comment
    block = [header + "\n", MANAGED_HEADER]
    kept_by_index = {
        item["index"]: item for item in merged if item.get("index") is not None
    }
    for index, raw in enumerate(section_lines):
        stripped = raw.strip()
        if stripped.startswith(MANAGED_HEADER_PREFIX):
            continue
        item = kept_by_index.get(index)
        if item is not None:
            block.append(render_entry(item))
            continue
        if parse_entry(raw) is not None:
            continue  # 已失效/重复的旧条目
        block.append(raw if raw.endswith("\n") else raw + "\n")
    for item in merged:
        if item.get("index") is None:
            block.append(render_entry(item))
    return block


def load_existing_entries(rc_path: Path) -> list[dict[str, Any]]:
    """读取 rc 现有 `[subprojects]` 条目（供面板统计与合并复用）。"""
    if not rc_path.exists():
        return []
    lines, header_idx, end = read_section(rc_path)
    if header_idx is None:
        return []
    return collect_entries(lines[header_idx + 1 : end])
