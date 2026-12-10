"""终端呈现构件：横幅、分隔线、面板 KV、折行与编译检测报告表。

这一层只排版、不判定。它认识"编译轮次""交叉引用"这类产品名词（文案本身就是
产品的一部分），但不决定该不该再编一轮。
"""

import contextlib
import logging
import os

from rich import box
from rich.table import Table
from rich.text import Text

from .console import console, console_stream, get_text_len, total_len
from .i18n import set_language

logger = logging.getLogger(__name__)

_ = set_language("ui_messages")
#: 编译报告表的文案在独立 .mo 域里。与 ui_messages 共用同一个翻译函数会让
#: 英文界面回退成中文，因此保留第二个翻译入口（域仍是 compile_report）。
_compile = set_language("compile_report")


# 各状态对应的样式配置：(装饰字符, 装饰样式, 外围分隔线样式, 消息样式)
# 阶段开始/进行中用 X；成功用 ▓ 红底白字；警告黄色 !；错误红色 ✕。
_STATE_STYLES: dict[str, tuple[str, str, str, str]] = {
    "additional": ("X", "red on white", "blue bold",    "red on white bold"),
    "running":    ("X", "red on white", "yellow bold",  "red on white bold"),
    "success":    ("▓", "red on white", "green bold",  "bold red on white"),
    "warning":    ("!", "yellow",       "yellow bold", "bold yellow"),
    "error":      ("✕", "red",          "red bold",    "bold red"),
}


def print_message(message, state=None, *, output=None):
    if output is None:
        output = console
    if state is None:
        output.print(message)
        return

    in_dec_chars, in_dec_chars_style, out_dec_chars_style, message_style = _STATE_STYLES.get(
        state, ("=", "white bold", "white bold", "white bold")
    )
    out_dec_chars = "="

    padding_size = total_len - get_text_len(message) - 4
    if padding_size < 0:
        left_banner = ""
        right_banner = ""
    else:
        left_padding = padding_size // 2
        right_padding = padding_size - left_padding
        left_banner = in_dec_chars * left_padding
        right_banner = in_dec_chars * right_padding

    banner = (
        f"[{in_dec_chars_style}]{left_banner}[/{in_dec_chars_style}]"
        + f"[{message_style}]| {message} |[/{message_style}]"
        + f"[{in_dec_chars_style}]{right_banner}[/{in_dec_chars_style}]"
    )

    output.print("\n" + out_dec_chars * total_len, style=f"{out_dec_chars_style}")
    output.print(banner)
    output.print(out_dec_chars * total_len + "\n", style=f"{out_dec_chars_style}")


def phase_header(title: str, *, output=None) -> None:
    """单行 ``=`` 居中阶段头（``-ap`` / ``-sp`` 面板版式；不铺 X 三行横幅）。"""
    if output is None:
        output = console
    pad = total_len - get_text_len(title) - 2
    left = pad // 2
    right = pad - left
    output.print("=" * left + f" {title} " + "=" * right)
    output.print()


@contextlib.contextmanager
def suppressed_output(quiet: bool):
    """批次子流程 / 打包流程静默：把共享 console 与日志处理器的流切到 devnull。

    ``quiet=False``（如 ``-vb`` 详细模式）时原样放行；退出后恢复跟随 ``sys.stdout``。
    """
    if not quiet:
        yield
        return
    devnull = open(os.devnull, "w", encoding="utf-8")
    console_stream.switch_to(devnull)
    try:
        yield
    finally:
        console_stream.restore()
        devnull.close()


#: 面板 KV 列布局：标签宽 14，冒号对齐，值列缩进固定。
PANEL_LABEL_W = 14
PANEL_DOTS = ":"
PANEL_VALUE_COL = 2 + PANEL_LABEL_W + 1 + len(PANEL_DOTS) + 1


def panel_rule(char: str = "=", *, style: str = "bold green") -> None:
    """打印满宽分隔线；宽度固定 ``total_len``，不跟随终端拉伸。"""
    console.print(char * total_len, style=style)


def category_header(label: str, detail: str = "") -> None:
    """``+-- [分类] · 计数`` 分类头；``+--`` 与填充线琥珀，分类名 bold，补充说明 dim。"""
    detail_part = f" · {detail}" if detail else ""
    prefix = f"+-- [{label}]{detail_part} "
    dashes = max(0, total_len - get_text_len(prefix))
    console.print(
        Text.assemble(
            ("+-- ", "bold #d79921"),
            (f"[{label}]", "bold"),
            (detail_part, "dim"),
            (" " + "-" * dashes, "bold #d79921"),
        )
    )


def _wrap_segment(text: str, width: int) -> list[str]:
    """单个段落的折行实现；长路径优先在 ``\\``/``/`` 与中文标点处断。"""
    rows: list[str] = []
    current = ""
    current_w = 0
    last_sep = -1
    for ch in text:
        ch_w = get_text_len(ch)
        if current and current_w + ch_w > width:
            if last_sep >= 0:
                rows.append(current[: last_sep + 1])
                current = current[last_sep + 1 :]
                current_w = get_text_len(current)
            else:
                rows.append(current)
                current = ""
                current_w = 0
            last_sep = -1
        current += ch
        current_w += ch_w
        if ch in "\\/，。；：、！？":
            last_sep = len(current) - 1
    rows.append(current)
    return rows


def wrap_display(text: str, width: int) -> list[str]:
    """按终端显示宽度折行；``\\n`` 视为强制换行。"""
    rows: list[str] = []
    for segment in str(text).split("\n"):
        rows.extend(_wrap_segment(segment, width))
    return rows


def panel_kv(
    label: str,
    value: str | Text,
    *,
    value_style: str = "",
    label_style: str = "bold cyan",
    output=None,
) -> None:
    """一行「标签 ······ 值」；值超宽时续行缩进到值列对齐。

    ``value`` 可为纯字符串（按宽度折行）或预构建的 ``Text``（分段样式原样保留，
    不再解析行内 ``[style]`` 标记，避免徽标标签原样泄漏到终端）。
    """
    if output is None:
        output = console
    label_pad = " " * max(0, PANEL_LABEL_W - get_text_len(label))
    if isinstance(value, Text):
        line = Text("  ")
        line.append(label + label_pad, style=label_style)
        line.append(" " + PANEL_DOTS + " ", style="dim")
        line.append(value)
        output.print(line)
        return

    value_width = total_len - PANEL_VALUE_COL
    rows = wrap_display(value, value_width)

    line = Text("  ")
    line.append(label + label_pad, style=label_style)
    line.append(" " + PANEL_DOTS + " ", style="dim")
    line.append(rows[0], style=value_style or None)
    output.print(line)
    for cont in rows[1:]:
        output.print(Text(" " * PANEL_VALUE_COL).append(cont, style=value_style or None))


def magic_comment_desc_table():
    magic_comment_desc_dic = {
        "% !TEX program = XeLaTeX": _("指定编译程序: XeLaTeX PdfLaTeX LuaLaTeX"),
        "% !TEX root = main.tex": _("指定待编译主文件名，仅支持根目录下的文件"),
        "% !TEX outdir = out_folder": _("指定编译结果存放位置，仅支持文件夹名称"),
        "% !TEX auxdir = aux_folder": _("指定辅助文件存放位置，仅支持文件夹名称"),
    }
    try:
        table = Table(
            show_header=True,
            header_style="bold dark_orange",
            box=box.ASCII_DOUBLE_HEAD,
            title=_("魔法注释说明表"),
        )

        table.add_column("No.", justify="center", no_wrap=True)
        table.add_column(
            Text("Magic Comment", justify="center"),
            style="cyan",
            justify="left",
            no_wrap=True,
        )
        table.add_column(
            Text("Description", justify="center"),
            style="dark_cyan",
            justify="left",
            no_wrap=True,
        )

        for i, (key, value) in enumerate(magic_comment_desc_dic.items()):
            table.add_row(f"{i + 1}", key, value)
    except (ValueError, TypeError, AttributeError) as e:
        logger.error(_("打印魔法注释说明表时出错: ") + str(e))
    else:
        return table


DIVIDER_CHAR = "-"
DIVIDER_STYLE = "cyan bold"


def print_compile_separator(divider_char: str = DIVIDER_CHAR, style: str = DIVIDER_STYLE) -> None:
    console.print(divider_char * total_len, style=style)


ORDER: list[tuple[str, str, tuple[str, str]]] = [
    (_compile("文献检测"), "bib", (_compile("参考文献引用计数无变化，参考文献解析稳定"), _compile("需要额外执行编译以解析生成参考文献"))),
    (_compile("索引检测"), "idx", (_compile("索引词汇表内容未变动，索引生成稳定"), _compile("索引文件存在变动，需要重新编译索引"))),
    (_compile("目录变化"), "toc", (_compile("目录条目未发生变更，目录生成稳定"), _compile("目录内容发生变动，需要重新生成目录"))),
    (_compile("交叉引用"), "aux", (_compile("交叉引用锚点未发生变更，引用解析稳定"), _compile("辅助文件已发生变更，需再次编译解析引用关系"))),
    (_compile("书签文件"), "out", (_compile("PDF 书签条目未发生变更，书签生成稳定"), _compile("PDF 书签信息发生变动，需要重新生成书签"))),
    (_compile("日志信号"), "log", (_compile("未检测到需要重编译的 LaTeX 警告信号，本次迭代稳定"), _compile("日志检测到重编译警告，要求多次迭代编译"))),
]

NAME_WIDTH = 8

# 停止原因 → 结论文案。用常量而非散落的 if 分支，便于新增停止策略时只改一处。
STOP_REASON_MESSAGES: dict[str, str] = {
    "converged": _compile("无需额外执行 %(prog)s 编译。"),
    "stable": _compile("辅助文件与日志信号均已稳定，继续编译不会再改变结果，已提前停止。"),
    "fixed_point": _compile("本轮编译未改变任何辅助文件（已到达不动点），继续编译不会产生新结果，已提前停止。"),
    "cycle": _compile("检测到辅助文件在两种状态之间循环震荡，继续编译无法收敛，已提前停止。"),
    "log_stalled": _compile("日志中只剩未定义引用/重复标签这类必须改源码才能消除的信号，再编译不会改变结果，已提前停止。"),
    "tool-pending": _compile("外部工具（BibTeX/索引等）刚生成了新的辅助文件，但额外编译预算已用尽；TeX 尚未把这些结果读进 PDF，构建未完全收敛。"),
    "limit": _compile("已达额外编译安全上限，停止调度。"),
}


def print_compile_report(
    round_index: int,
    next_extra_compilations: int,
    total_compilations: int,
    dims: dict[str, int],
    compiled_program: str = "",
    *,
    max_extra: int,
    reached_limit: bool = False,
    stop_reason: str = "",
) -> None:
    actual_program = compiled_program

    console.print(
        "[bold magenta][" + _compile("检测报告") + "][/bold magenta] "
        "[yellow](" + _compile("第") + " " + str(round_index) + " " + _compile("轮") + ")[/yellow] "
    )

    for name, tag, (stable_msg, unstable_msg) in ORDER:
        val = dims.get(tag, -1)
        if val < 0:
            # 项目未使用该功能模块，跳过报告输出，避免误导性的"稳定"提示
            continue
        if val == 0:
            mark = "[bold green][√][/bold green]"
            detail = f"[green]{stable_msg}[/green]"
        else:
            mark = r"[bold yellow]\[x][/bold yellow]"
            detail = f"[yellow]{unstable_msg}[/yellow]"
        console.print(
            f" [bold cyan]{name:<{NAME_WIDTH}s}[/bold cyan]"
            f"[bold]({tag})[/bold] : {mark} --> {detail}"
        )

    console.print()

    # all_zero 只判断启用维度（val >= 0）的状态，未启用维度不参与
    active_vals = [dims.get(tag, -1) for _, tag, _ in ORDER if dims.get(tag, -1) >= 0]
    all_zero = all(v == 0 for v in active_vals) if active_vals else True

    reason = stop_reason or ("converged" if all_zero else "")
    if not reason and reached_limit:
        reason = "limit"

    if reason == "converged":
        console.print(
            "[bold magenta]" + _compile("结论：") + "[/bold magenta] "
            "[green]" + _compile("无需额外执行 %(prog)s 编译。") % {"prog": actual_program} + "[/green]"
        )
        console.print(
            "[cyan]" + _compile("本次累计编译总次数：%(total)s 次") % {"total": total_compilations} + "[/cyan]"
        )
    elif reason:
        style = "bold red" if reason == "limit" else "bold yellow"
        template = STOP_REASON_MESSAGES.get(reason, STOP_REASON_MESSAGES["stable"])
        console.print(
            "[bold magenta]" + _compile("结论：") + "[/bold magenta] "
            f"[{style}]" + template % {"prog": actual_program} + f"[/{style}]"
        )
        console.print(
            "[cyan]" + _compile("本次累计编译总次数：%(total)s 次") % {"total": total_compilations} + "[/cyan]"
        )
    else:
        console.print(
            "[bold magenta]" + _compile("结论：") + "[/bold magenta] "
            "[yellow]"
            + _compile("需额外进行 %(next)s 次 %(prog)s 编译。") % {"next": next_extra_compilations, "prog": actual_program}
            + "[/yellow]"
        )

    if reached_limit and reason != "limit":
        console.print(
            "[bold red]" + _compile("已达 %(max_extra)s 次额外编译安全上限，停止调度。") % {"max_extra": max_extra} + "[/bold red]"
        )
