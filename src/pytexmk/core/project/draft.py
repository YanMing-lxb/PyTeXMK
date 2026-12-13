"""草稿模式的纯文本改写：给 ``\\documentclass`` 加/去 ``draft`` 选项。

只做「文本 -> 文本」：不碰文件系统、不注册 ``atexit``。进程级状态（标记文件、
``atexit`` 兜底、已改写集合）仍由 :class:`core.project.MainFileOperation` 管理，
这样“失败也必须还原”的时序不受搬动影响。
"""

import re

from ...io.texfiles import mask_tex_noncode

#: 匹配 ``\\documentclass[opts]{class}``。正则只在**非代码掩码**上运行，
#: 因此注释、verbatim 等区域不会命中；开/关草稿模式共用同一模式与替换函数。
DOCUMENTCLASS_RE = re.compile(
    r"\\documentclass(?:\[(?P<opts>[^\]]*)\])?\{(?P<class>[^\}]*)\}"
)


def _rewrite_documentclass(text: str, *, enable_draft: bool) -> str:
    """只改写真实导言区里的 ``\\documentclass``。

    直接在原文上使用正则无法可靠处理「% 后有任意空白」的注释、verbatim 环境
    和 ``\\verb``；这里复用 ``mask_tex_noncode`` 生成等长掩码，在掩码上定位
    命令，再按原始跨度回填替换结果。
    """
    masked = mask_tex_noncode(text)
    pieces: list[str] = []
    cursor = 0
    for match in DOCUMENTCLASS_RE.finditer(masked):
        options = documentclass_options(match["opts"] or "", enable_draft)
        opts = f"[{options}]" if options else ""
        replacement = f"\\documentclass{opts}{{{match['class']}}}"
        pieces.append(text[cursor : match.start()])
        pieces.append(replacement)
        cursor = match.end()
    if not pieces:
        return text
    pieces.append(text[cursor:])
    return "".join(pieces)


def documentclass_options(options: str, enable_draft: bool) -> str:
    """按逗号切分 \\documentclass 选项，增/删 draft 后保持其余选项的原有顺序。"""
    current = [opt.strip() for opt in options.split(",") if opt.strip()]
    if enable_draft:
        if "draft" not in current:
            current.append("draft")
    else:
        current = [opt for opt in current if opt != "draft"]
    return ",".join(current)


def add_draft_option(text: str) -> str:
    """给每个 ``\\documentclass`` 补上 ``draft``；已存在则不重复添加。"""
    return _rewrite_documentclass(text, enable_draft=True)


def remove_draft_option(text: str) -> str:
    """摘除 ``\\documentclass`` 里的 ``draft``；其余选项与顺序保持不变。"""
    return _rewrite_documentclass(text, enable_draft=False)
