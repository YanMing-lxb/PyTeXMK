"""pdflatex 兼容性体检与导言区净化：只报告、只注释，不改写正文。"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from ...base.i18n import set_language
from ...io.texfiles import mask_tex_noncode

_ = set_language("submission")


PDFLATEX_INCOMPATIBLE = {
    "fontspec": _("pdflatex 不支持 fontspec（只能用 Xe/LuaLaTeX）；注释该宏包后字体回落到 Computer Modern"),
    "unicode-math": _("pdflatex 不支持 unicode-math；注释该宏包后数学符号需改成 ASCII 写法"),
    "ctex": _("ctex 依赖 xeCJK/fontspec，只能 XeLaTeX/LuaLaTeX 编译；中文正文无法用 pdflatex 处理"),
    "xeCJK": _("xeCJK 只能 XeLaTeX 编译；中文正文无法用 pdflatex 处理"),
    "luacode": _("luacode 只能 LuaLaTeX 编译；相关代码块需手工改写"),
    "luatexja": _("luatexja 只能 LuaLaTeX 编译；日文正文无法用 pdflatex 处理"),
    "polyglossia": _("polyglossia 需 XeLaTeX/LuaLaTeX；pdflatex 请用 babel"),
    "selnolig": _("selnolig 需 LuaLaTeX；已注释"),
    "microtype": "",  # 兼容，保留占位便于扩展
}


_PACKAGE_RE = re.compile(r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]*)\}")


_PACKAGE_LINE_RE = re.compile(
    r"^\s*\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]*)\}(?P<rest>.*)$"
)


_FONT_SETUP_REAL_PREFIXES = (
    "\\setmainfont",
    "\\setsansfont",
    "\\setmonofont",
    "\\setmathfont",
    "\\setCJKmainfont",
    "\\setCJKsansfont",
    "\\setCJKmonofont",
    "\\setCJKfamilyfont",
    "\\newfontfamily",
    "\\defaultfontfeatures",
    "\\xeCJKsetup",
    "\\ctexset",
)


@dataclass
class CompatReport:
    """pdflatex 兼容性体检结果：只报问题，不做任何改写。"""

    #: 非 ASCII 字符 → 出现次数（提交副本原样保留，需用户自己改成 ASCII 写法）
    non_ascii_chars: dict[str, int] = field(default_factory=dict)
    incompatible_packages: dict[str, str] = field(default_factory=dict)  # 宏包 → 原因
    tex_files: list[Path] = field(default_factory=list)
    #: 字符 → 前若干处 ``文件:行号``，写进诊断日志供排查
    char_locations: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.non_ascii_chars and not self.incompatible_packages


def _package_names(text: str) -> set[str]:
    """取出文档加载的所有宏包名（支持一行多个、``\\RequirePackage``）。

    调用方必须传入已经屏蔽注释/verbatim 的文本；``% \\usepackage{fontspec}``
    只是说明文字，不是真实依赖。
    """
    names: set[str] = set()
    for match in _PACKAGE_RE.finditer(text):
        for name in match.group(1).split(","):
            name = name.strip()
            if name:
                names.add(name)
    return names


def scan_compat(root: Path, sources: Iterable[Path]) -> CompatReport:
    """扫描**即将打包**的 ``.tex``：只报告 pdflatex 处理不了的内容，不改写任何字符。

    调用方（``build_pack``）传入实际 staged 的文件；没有“扫整个项目”的模式，
    否则没进包的稿件（如另一语种版本）会把无关字符算进告警。
    """
    root = Path(root)
    report = CompatReport()
    for tex in sources:
        if tex.suffix.lower() != ".tex" or not tex.is_file():
            continue
        report.tex_files.append(tex)
        try:
            text = tex.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            relative = tex.relative_to(root).as_posix()
        except ValueError:
            relative = tex.name
        # 注释里的 \usepackage 是说明，不是加载；verbatim/comment 里的内容也只是示例。
        masked = mask_tex_noncode(text)
        for name in _package_names(masked):
            if PDFLATEX_INCOMPATIBLE.get(name):
                report.incompatible_packages[name] = PDFLATEX_INCOMPATIBLE[name]
        for line_no, line in enumerate(masked.splitlines(), 1):
            for char in line:
                if ord(char) <= 127:
                    continue
                report.non_ascii_chars[char] = report.non_ascii_chars.get(char, 0) + 1
                slots = report.char_locations.setdefault(char, [])
                spot = f"{relative}:{line_no}"
                if not slots or slots[-1] != spot:
                    slots.append(spot)
    return report


def sanitize_preamble(text: str) -> tuple[str, list[str]]:
    """把导言区改成 pdflatex 能吃的版本。

    只处理导言区（``\\begin{document}`` 之前）：

    * 注释 fontspec / unicode-math / ctex / xeCJK / luacode / luatexja /
      polyglossia / selnolig（以及伴随的 ``\\setmainfont`` 等字体设置）；
    * 补 ``fontenc``/``inputenc``/``textcomp``（缺什么补什么）；
    * 一行加载多个宏包时，只摘掉不兼容的那个，保留同行的兼容宏包。
    """
    marker = "\\begin{document}"
    index = text.find(marker)
    if index < 0:
        return text, []
    preamble, body = text[:index], text[index:]
    notes: list[str] = []
    masked = mask_tex_noncode(text)
    masked_preamble, masked_body = masked[:index], masked[index:]

    def rewrite_line(line: str, masked: str) -> str:
        ending = line[len(line.rstrip("\r\n")):]
        stripped = line.lstrip()
        if stripped.startswith("%"):
            return line
        start = len(line) - len(stripped)
        if start < len(masked) and masked[start] != line[start]:
            # 行首命令落在被屏蔽的区块（verbatim/comment 环境）内，不是真实加载。
            return line
        match = _PACKAGE_LINE_RE.match(stripped)
        if match:
            names = [n.strip() for n in match.group(1).split(",") if n.strip()]
            bad = [n for n in names if PDFLATEX_INCOMPATIBLE.get(n)]
            if bad:
                good = [n for n in names if n not in bad]
                notes.extend(
                    _("注释不兼容宏包") + f" \\usepackage{{{name}}}" for name in bad
                )
                if good:
                    rest = match.group("rest").rstrip("\r\n")
                    return f"\\usepackage{{{','.join(good)}}}{rest}" + ending
                return f"% [pytexmk] {stripped.rstrip()}" + ending
            return line
        if any(stripped.startswith(prefix) for prefix in _FONT_SETUP_REAL_PREFIXES):
            notes.append(_("注释字体设置") + f" {stripped.split('{')[0].strip()}")
            return f"% [pytexmk] {stripped.rstrip()}" + ending
        return line

    line_pairs = zip(
        preamble.splitlines(keepends=True),
        masked_preamble.splitlines(keepends=True),
        strict=True,
    )
    preamble = "".join(rewrite_line(line, masked) for line, masked in line_pairs)

    # 「已存在」的判断只看真实加载/真实用法，注释里提到的宏包或命令不算。
    additions: list[str] = []
    if "fontenc" not in masked_preamble:
        additions.append("\\usepackage[T1]{fontenc}")
        notes.append(_("补 \\usepackage[T1]{fontenc}"))
    if "inputenc" not in masked_preamble:
        additions.append("\\usepackage[utf8]{inputenc}")
        notes.append(_("补 \\usepackage[utf8]{inputenc}"))
    if "textcomp" not in masked_preamble and any(
        cmd in masked_preamble + masked_body
        for cmd in (
            "\\textregistered", "\\texttrademark", "\\textperthousand",
            "\\texteuro", "\\textyen", "\\textdegree", "\\textmu", "\\textbullet",
        )
    ):
        additions.append("\\usepackage{textcomp}")
        notes.append(_("补 \\usepackage{textcomp}"))

    if additions:
        newline = "\r\n" if "\r\n" in text else "\n"
        block = (
            "% [pytexmk] pdflatex compatibility patch" + newline
            + newline.join(additions) + newline
        )
        doc = re.search(r"\\documentclass(?:\[[^\]]*\])?\{[^}]*\}", preamble)
        preamble = (
            preamble[: doc.end()] + newline + block + preamble[doc.end():]
            if doc
            else block + preamble
        )

    return preamble + body, notes
