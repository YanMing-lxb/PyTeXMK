"""草稿模式的纯文本改写：给 ``\\documentclass`` 加/去 ``draft`` 选项。

只做「文本 -> 文本」：不碰文件系统、不注册 ``atexit``。进程级状态（标记文件、
``atexit`` 兜底、已改写集合）仍由 :class:`core.project.MainFileOperation` 管理，
这样“失败也必须还原”的时序不受搬动影响。
"""

import re

#: 匹配 ``\\documentclass[opts]{class}``（跳过被注释掉的行首命令）。
#: 开/关草稿模式共用同一个模式与同一个替换函数，避免两处正则漂移。
DOCUMENTCLASS_RE = re.compile(
    r"(?<!%)(?<!% )(?<!%  )\\documentclass(?:\[(?P<opts>[^\]]*)\])?\{(?P<class>[^\}]*)\}"
)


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

    def _sub(match: re.Match[str]) -> str:
        options = documentclass_options(match["opts"] or "", True)
        opts = f"[{options}]" if options else ""
        return f"\\documentclass{opts}{{{match['class']}}}"

    return DOCUMENTCLASS_RE.sub(_sub, text)


def remove_draft_option(text: str) -> str:
    """摘除 ``\\documentclass`` 里的 ``draft``；其余选项与顺序保持不变。"""

    def _sub(match: re.Match[str]) -> str:
        options = documentclass_options(match["opts"] or "", False)
        opts = f"[{options}]" if options else ""
        return f"\\documentclass{opts}{{{match['class']}}}"

    return DOCUMENTCLASS_RE.sub(_sub, text)
