"""投稿包兼容性问题压缩与告警展示。"""

from rich.text import Text

from ..base.console import console, get_text_len, total_len
from ..base.i18n import set_language
from ..base.messages import category_header as _category_header
from ..base.messages import wrap_display as _wrap_display

_ = set_language("cli_workflow")


def char_file_count(compat) -> int:
    """出现非 ASCII 字符的文件数（按 ``文件:行号`` 的冒号前一段去重）。"""
    files = {
        spot.rsplit(":", 1)[0]
        for spots in compat.char_locations.values()
        for spot in spots
        if spot
    }
    return len(files)


def pack_issue_lines(compat, *, sanitize: bool, verbose: bool = False) -> list[str]:
    """把兼容性问题压成“一处一行”，供终端只显示最前面的几条。

    同一个 ``文件:行号`` 上的多个字符合并成一行（``文件:行号  字 字（N 种）``），
    只有重复出现才写 ``×N``；``verbose`` 改为逐字符一行并列出全部位置。
    ``sanitize=True`` 时不兼容宏包已被导言区净化注释，不算待办，不再进入错误清单。
    """
    issues: list[str] = []
    if not sanitize:
        for package, reason in compat.incompatible_packages.items():
            width = max(20, total_len - 6 - get_text_len(package) - 2)
            rows = _wrap_display(reason, width)
            text = f"{package}: {rows[0]}"
            issues.append(text + "…" if len(rows) > 1 else text)
    if verbose:
        for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: (-kv[1], kv[0])):
            spots = compat.char_locations.get(char) or [""]
            suffix = f" ×{count}" if count > 1 else ""
            issues.append(f"{', '.join(spots)}  {char} (U+{ord(char):04X}){suffix}")
        return issues

    groups: dict[str, list[str]] = {}
    for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: (-kv[1], kv[0])):
        spots = compat.char_locations.get(char) or []
        # 没有位置信息时不能拿空字符串当 key 合并，否则所有字符会挤成一行。
        key = spots[0] if spots else f"~{char}"
        groups.setdefault(key, []).append(f"{char}×{count}" if count > 1 else char)
    for key, tokens in groups.items():
        if key.startswith("~"):
            issues.append(" ".join(tokens))
        elif len(tokens) > 1:
            issues.append(
                f"{key}  {' '.join(tokens)}" + _("（%(n)s 种）") % {"n": len(tokens)}
            )
        else:
            issues.append(f"{key}  {tokens[0]}")
    return issues


def print_pack_issues(compat, *, sanitize: bool, verbose: bool) -> None:
    issues = pack_issue_lines(compat, sanitize=sanitize, verbose=verbose)
    pkg_pending = 0 if sanitize else len(compat.incompatible_packages)

    # 问题块：分类头给出“字符数/文件数”，条目只列前 5 项（-vb 时全列），
    # 其余指向诊断日志；块内提示已并入标题。
    if issues:
        console.print()
        chars = len(compat.non_ascii_chars)
        counts = [f"{chars}c", f"{char_file_count(compat)}f"]
        if pkg_pending:
            counts.append(f"{pkg_pending}p")
        counts = [item for item in counts if item[:-1] != "0"]
        _category_header(_("扫描解析"), "/".join(counts))
        if verbose:
            console.print(
                Text("  " + _("计数：c 字符 / f 文件 / p 宏包"), style="dim")
            )
        if not verbose and len(issues) <= 5:
            console.print(
                Text(
                    "  " + _("pdflatex 无法处理以下内容（逐字位置与全部计数见诊断日志）"),
                    style="bold red",
                )
            )
        limit = len(issues) if verbose else 5
        for issue in issues[:limit]:
            for line in _wrap_display(issue, total_len - 4):
                console.print(Text("    " + line, style="red"))
        if len(issues) > limit:
            console.print(
                Text("    " + _("其余 %(n)s 项见诊断日志") % {"n": len(issues) - limit}, style="dim")
            )
