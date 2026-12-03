import logging

from rich import box
from rich.table import Table
from rich.text import Text

from pytexmk.language import set_language
from pytexmk.timing import get_text_len, total_len
from pytexmk.ui_theme import console

logger = logging.getLogger(__name__)

_ = set_language("ui_messages")

# 各状态对应的样式配置：(装饰字符, 装饰样式, 外围分隔线样式, 消息样式)
# 阶段开始/进行中一律用“=”白线横幅：蓝色（additional）/黄色（running）；
# 成功用 ▓ 红底白字；警告黄色 !；错误红色 ✕。
_STATE_STYLES: dict[str, tuple[str, str, str, str]] = {
    "additional": ("=", "blue bold",    "blue bold",   "bold"),
    "running":    ("=", "yellow bold",  "yellow bold", "bold"),
    "success":    ("▓", "red on white", "green bold",  "bold red on white"),
    "warning":    ("!", "yellow",       "yellow bold", "bold yellow"),
    "error":      ("✕", "red",          "red bold",    "bold red"),
}


def print_message(message, state=None):
    if state is None:
        console.print(message)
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

    console.print("\n" + out_dec_chars * total_len, style=f"{out_dec_chars_style}")
    console.print(banner)
    console.print(out_dec_chars * total_len + "\n", style=f"{out_dec_chars_style}")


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


def stage_rule(label: str, *, state: str = "additional") -> None:
    """一行式阶段分隔 ``==== 阶段名 ====``，取 ``state`` 的分隔线配色。

    与 ``print_message`` 的三行横幅区别：不出上下满宽线、不加 ``|``，
    用于面板内的阶段推进（如 ``-sp`` 的收集依赖 / 编译验证 / 产物检查）。
    """
    in_dec_chars, _, out_dec_chars_style, _ = _STATE_STYLES.get(
        state, ("=", "white bold", "white bold", "white bold")
    )
    text = f" {label} "
    padding = max(0, total_len - get_text_len(text))
    left = padding // 2
    right = padding - left
    console.print(
        Text.assemble(
            (in_dec_chars * left, out_dec_chars_style),
            (text, "bold"),
            (in_dec_chars * right, out_dec_chars_style),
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
) -> None:
    """一行「标签 ······ 值」；值超宽时续行缩进到值列对齐。

    ``value`` 可为纯字符串（按宽度折行）或预构建的 ``Text``（分段样式原样保留，
    不再解析行内 ``[style]`` 标记，避免徽标标签原样泄漏到终端）。
    """
    label_pad = " " * max(0, PANEL_LABEL_W - get_text_len(label))
    if isinstance(value, Text):
        line = Text("  ")
        line.append(label + label_pad, style=label_style)
        line.append(" " + PANEL_DOTS + " ", style="dim")
        line.append(value)
        console.print(line)
        return

    value_width = total_len - PANEL_VALUE_COL
    rows = wrap_display(value, value_width)

    line = Text("  ")
    line.append(label + label_pad, style=label_style)
    line.append(" " + PANEL_DOTS + " ", style="dim")
    line.append(rows[0], style=value_style or None)
    console.print(line)
    for cont in rows[1:]:
        console.print(Text(" " * PANEL_VALUE_COL).append(cont, style=value_style or None))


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
