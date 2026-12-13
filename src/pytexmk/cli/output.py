"""CLI 侧的输出端口实现：把 core/io 的语义消息渲染成既有 Rich 终端样式。"""

from collections.abc import Sequence

from rich.text import Text

from ..base.console import console
from ..base.messages import (
    panel_kv,
    print_compile_report,
    print_compile_separator,
    print_message,
)
from ..base.output import CompileReport, MessageCategory, MessageLevel
from ..base.terminal_layout import default_log_width

_LEVEL_STYLE = {
    "plain": None,
    "muted": "dim",
    "accent": "status",
    "success": "success",
    "warning": "warning",
    "error": "error",
}


class RichOutput:
    """保持既有终端版式的 OutputPort 实现。"""

    def message(self, text: str, category: MessageCategory) -> None:
        print_message(text, category)

    def line(self, text: str, level: MessageLevel = "plain") -> None:
        console.print(Text(text, style=_LEVEL_STYLE[level]))

    def stream_line(self, text: str, level: MessageLevel = "plain") -> None:
        # 子进程实时回显按日志口径折行（上限 100、窄终端跟随、下限 40），与内部
        # 警告/错误的宽度统一；折行只发生在显示层，不落盘、不回写日志文件。
        body = Text(text, style=_LEVEL_STYLE[level])
        for wrapped in body.wrap(console, default_log_width()):
            console.print(wrapped, no_wrap=True, overflow="crop")

    def command(self, prefix: str, rows: Sequence[str]) -> None:
        line = Text(prefix, style="bold")
        line.append(rows[0], style="cyan")
        console.print(line)
        for row in rows[1:]:
            console.print(Text(row, style="cyan"))

    def segments(self, parts: Sequence[tuple[str, str]]) -> None:
        """仅 CLI 视图使用的多段文本；不属于 core/io 的语义端口。"""
        line = Text()
        for text, style in parts:
            line.append(text, style=None if style == "plain" else style)
        console.print(line)

    def panel_kv(
        self,
        label: str,
        value: str,
        *,
        value_style: str = "",
        label_style: str = "bold cyan",
    ) -> None:
        """仅 CLI 视图使用的面板行；不属于 core/io 的语义端口。"""
        panel_kv(
            label,
            value,
            value_style=value_style,
            label_style=label_style,
            output=console,
        )

    def separator(self) -> None:
        print_compile_separator()

    def compile_report(self, report: CompileReport) -> None:
        print_compile_report(
            round_index=report.round_index,
            next_extra_compilations=report.next_extra_compilations,
            total_compilations=report.total_compilations,
            dims=report.dims,
            compiled_program=report.compiled_program,
            max_extra=report.max_extra,
            reached_limit=report.reached_limit,
            stop_reason=report.stop_reason,
        )
