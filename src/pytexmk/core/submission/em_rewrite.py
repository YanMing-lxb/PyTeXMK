"""EM 提交副本的 TeX 路径改写。"""

from pathlib import Path

from ...base.i18n import set_language
from ...io.texfiles import mask_tex_noncode
from .em_scan import (
    DYNAMIC_TOKEN_RE,
    REF_COMMAND_RE,
    graphics_prefixes,
    rel_posix,
    resolve_ref_token,
)

_ = set_language("submission")


def em_rewrite_tex(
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
    matches = list(REF_COMMAND_RE.finditer(masked))
    if not matches:
        return text
    prefixes = graphics_prefixes(tex_dir, text)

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
            if DYNAMIC_TOKEN_RE.search(stripped):
                issues.append(
                    f"{rel.as_posix()}:{line_no} "
                    + _("动态路径无法自动解析: ") + stripped + " "
                    + _("（需手工映射到平铺后的文件名）")
                )
                new_parts.append(token)
                continue
            resolved = resolve_ref_token(root, tex_dir, prefixes, stripped, cmd)
            if resolved is not None:
                rel_key = ref_index.get(resolved) or rel_posix(root, resolved)
                if rel_key in flat_by_rel:
                    new_parts.append(flat_by_rel[rel_key])
                    continue
            new_parts.append(token)
        old = match.group(0)
        arg_start, arg_end = match.span("arg")
        relative_start = arg_start - match.start()
        relative_end = arg_end - match.start()
        # 只替换参数跨度：`\input{input}` 里的命令名不能跟着被替换。
        new = old[:relative_start] + ", ".join(new_parts) + old[relative_end:]
        pieces.append(text[cursor:match.start()])
        pieces.append(new)
        cursor = match.end()
    pieces.append(text[cursor:])
    return "".join(pieces)
