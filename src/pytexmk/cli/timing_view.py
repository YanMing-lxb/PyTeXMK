"""CLI 耗时统计展示：Rich 表格、运行总时长与双列统计表。"""

import datetime
import itertools
import math
import re
import time

from rich import box
from rich.table import Table
from rich.text import Text

from ..base.console import console, total_len
from ..base.i18n import set_language
from ..base.timing import ordinal

_ = set_language("timing")

#: 固定步骤的 slug → msgid（msgid 在运行时才翻译）。
#: 字典值同时是运行时 ``_()`` 的键；提取器看不到字典字面量，这里用静态
#: 显式 ``_()`` 调用把这些 msgid 登记进 timing 域的 .pot/.po。新增条目时同步。
_FIXED_LABELS: dict[str, str] = {
    "detect_aux": _("检测辅助文件"),
    "detect_state": _("编译状态检测"),
    "dvipdfmx": _("DVIPDFMX 编译"),
    "pythontex": "pythontex",
    "bib2gls": _("bib2gls 编译"),
    "clear_all_aux_auxdir": _("清除所有的辅助文件"),
    "clear_aux_auxdir": _("清除文件夹内辅助文件"),
    "clear_aux_root": _("清除根目录内辅助文件"),
    "clear_out_outdir": _("清除文件夹内输出文件"),
    "clear_any_out_outdir": _("清除文件夹内输出文件"),
    "repair_pdf": _("修复 PDF 文件"),
    "move_aux_root": _("辅助文件->根目录"),
    "move_aux_auxdir": _("辅助文件->辅助目录"),
    "move_out_outdir": _("结果文件->输出目录"),
    "move_all_root": _("全辅助文件->根目录"),
}

#: 前缀类 slug：``bib_<engine>`` / ``index_<tool>`` 走 "%(args)s 编译"
_PREFIX_LABELS = ("bib_", "index_")

#: 计入 "LaTeX 编译时长" 的 slug 前缀（外部排版/文献/索引工具，不含 pythontex）
_LATEX_SLUG_PREFIXES = ("latex_", "dvipdfmx", "bib_", "bib2gls", "index_")

#: 重复工具的单次明细键：``bib_bibtex_1`` / ``index_makeindex_2``。
#: 明细键与合计键同时写入；明细不进表格，也不参与 LaTeX 时长求和。
_TOOL_DETAIL_PATTERN = re.compile(r"^(bib_|index_)(?P<tool>.+)_(?P<round>\d+)$")


def display_name(slug: str, program: str = "") -> str:
    """把稳定 slug 翻译成当前语言的显示名（未知 slug 原样返回）。"""
    msgid = _FIXED_LABELS.get(slug)
    if msgid is not None:
        return _(msgid)
    if slug == "latex_after_pythontex":
        return _("%(args)s (pythontex 后)") % {"args": program}
    if slug.startswith("latex_") and slug.removeprefix("latex_").isdigit():
        return f"{program} {ordinal(int(slug.removeprefix('latex_')))}".strip()
    for prefix in _PREFIX_LABELS:
        if slug.startswith(prefix):
            return _("%(args)s 编译") % {"args": slug.removeprefix(prefix)}
    return slug


def _is_latex_slug(slug: str) -> bool:
    return slug.startswith(_LATEX_SLUG_PREFIXES) and not _TOOL_DETAIL_PATTERN.match(slug)


def time_print(
    start_time,
    runtime_dict: dict[str, float],
    *,
    program: str = "",
    start_perf: float | None = None,
) -> None:
    """打印运行时长统计表（**不修改** 传入的 runtime_dict）。

    ``runtime_dict`` 只保存原始秒数（``--json`` 直接读它），派生项与格式化后的
    文本都存在本地副本里，避免调用方拿到被原地改写成字符串的字典。

    ``start_perf`` 给出时用单调时钟计算总时长；墙钟只用于“跨进程/跨机器”
    的兜底，NTP 校时或夏令时跳变不会污染统计。
    """
    run_time = datetime.datetime.now(tz=datetime.UTC) - start_time
    if start_perf is not None:
        total_seconds = time.perf_counter() - start_perf
    else:
        total_seconds = run_time.total_seconds()

    latex_steps = [k for k in runtime_dict if _is_latex_slug(k)]
    latex_seconds = sum(runtime_dict[k] for k in latex_steps)
    python_seconds = max(total_seconds - latex_seconds, 0.0)

    # 显示用的副本：原始步骤 + 三个派生汇总（键为已翻译的显示名）
    rows: dict[str, float] = {
        display_name(k, program): v
        for k, v in runtime_dict.items()
        if not _TOOL_DETAIL_PATTERN.match(k)
    }
    if latex_steps:
        rows[_("LaTeX 编译时长")] = latex_seconds
    rows[_("Python 运行时长")] = python_seconds
    rows[_("PyTeXMK 运行时长")] = total_seconds

    max_whole_digits = max(len(str(int(value or 0))) for value in rows.values())
    formatted = {
        name: f"{float(value or 0):0{max_whole_digits + 5}.4f} s" for name, value in rows.items()
    }

    console.print("\n" + "=" * total_len + "\n")

    table = Table(
        show_header=True,
        header_style="bold dark_orange",
        box=box.ASCII_DOUBLE_HEAD,
        title=_("PyTeXMK 运行时长统计表"),
    )
    for _i in range(2):
        table.add_column("No.", justify="center", no_wrap=True)
        table.add_column(Text(_("运行项目"), justify="center"), style="cyan", justify="left", no_wrap=True)
        table.add_column(_("运行时长"), style="green", justify="center", no_wrap=True)

    names = list(formatted)
    row_num = math.ceil(len(names) / 2)
    # 原表是"左列 1..row_num、右列 row_num+1..end"的列优先排布
    left = names[:row_num]
    right = names[row_num:] + [None] * (row_num - len(names[row_num:]))
    for index, (left_name, right_name) in enumerate(
        itertools.zip_longest(left, right, fillvalue=None), start=1
    ):
        row = [f"{index:02d}", left_name or "", formatted.get(left_name, "")]
        if right_name is None:
            row.extend(["", "", ""])
        else:
            row.extend([f"{index + row_num:02d}", right_name, formatted.get(right_name, "")])
        table.add_row(*row)

    console.print(table)
    print_elapsed(total_seconds)


def print_elapsed(total_seconds: float) -> None:
    whole_seconds, milliseconds = divmod(round(total_seconds * 1000), 1000)
    hours, remainder = divmod(whole_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    console.print(
        _("PyTeXMK 运行时长: ")
        + f"{hours} h {minutes} min {seconds} s {milliseconds} ms ({total_seconds:.3f} s total)"
    )


def pair_stats_table(
    title: str,
    entries: list[tuple[str, str]],
    *,
    item_label: str | None = None,
    value_label: str | None = None,
    right_entries: list[tuple[str, str]] | None = None,
    right_item_label: str | None = None,
    right_value_label: str | None = None,
) -> None:
    """双列对排布的统计表（与时长表同一构件、框线与配色）。

    ``entries`` 为左半 ``(项目名, 已格式化的值文本)``；``right_entries`` 可选，
    显式指定右半条目（不传时按列优先从 ``entries`` 切分）。左右两半表头标签
    可分别指定；No. 两位补零居中，项目名 cyan 左对齐，值 green 居中；
    表头 bold dark_orange，框线 ASCII_DOUBLE_HEAD。
    """
    if right_entries is None:
        row_num = math.ceil(len(entries) / 2)
        left = entries[:row_num]
        right = entries[row_num:] + [None] * (row_num - len(entries[row_num:]))
    else:
        left = entries
        right = right_entries + [None] * (max(0, len(left) - len(right_entries)))
    item_label = item_label or _("运行项目")
    value_label = value_label or _("运行时长")
    right_item_label = right_item_label or item_label
    right_value_label = right_value_label or value_label

    table = Table(
        show_header=True,
        header_style="bold dark_orange",
        box=box.ASCII_DOUBLE_HEAD,
        title=title,
    )
    table.add_column("No.", justify="center", no_wrap=True)
    table.add_column(_(item_label), style="cyan", justify="left", no_wrap=True)
    table.add_column(_(value_label), style="green", justify="center", no_wrap=True)
    table.add_column("No.", justify="center", no_wrap=True)
    table.add_column(_(right_item_label), style="cyan", justify="left", no_wrap=True)
    table.add_column(_(right_value_label), style="green", justify="center", no_wrap=True)

    for index, (left_entry, right_entry) in enumerate(
        itertools.zip_longest(left, right, fillvalue=None), start=1
    ):
        row = [
            f"{index:02d}",
            left_entry[0] if left_entry else "",
            left_entry[1] if left_entry else "",
        ]
        if right_entry is None:
            row.extend(["", "", ""])
        else:
            row.extend([f"{index + len(left):02d}", right_entry[0], right_entry[1]])
        table.add_row(*row)

    console.print(table)
