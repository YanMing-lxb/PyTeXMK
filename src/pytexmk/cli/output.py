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
from ..base.output import LineStyle, MessageCategory


class RichOutput:
    """保持既有终端版式的 OutputPort 实现。"""

    def message(self, text: str, category: MessageCategory) -> None:
        print_message(text, category)

    def line(self, text: str, style: LineStyle = "plain") -> None:
        console.print(Text(text, style=None if style == "plain" else style))

    def segments(self, parts: Sequence[tuple[str, LineStyle]]) -> None:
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
        panel_kv(
            label,
            value,
            value_style=value_style,
            label_style=label_style,
            output=console,
        )

    def separator(self) -> None:
        print_compile_separator()

    def compile_report(
        self,
        *,
        round_index: int,
        next_extra_compilations: int,
        total_compilations: int,
        dims: dict[str, int],
        compiled_program: str = "",
        max_extra: int,
        reached_limit: bool = False,
        stop_reason: str = "",
    ) -> None:
        print_compile_report(
            round_index=round_index,
            next_extra_compilations=next_extra_compilations,
            total_compilations=total_compilations,
            dims=dims,
            compiled_program=compiled_program,
            max_extra=max_extra,
            reached_limit=reached_limit,
            stop_reason=stop_reason,
        )
