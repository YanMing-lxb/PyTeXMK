"""Core/io 与终端展示之间的最小输出端口。

这一层只定义语义，不依赖 Rich；CLI 侧用具体适配器把消息渲染成终端输出。
core/io 不应直接 import ``rich`` 或 ``base.console`` / ``base.messages``。
"""

from collections.abc import Sequence
from typing import Literal, Protocol

MessageCategory = Literal["additional", "running", "success", "warning", "error"]
LineStyle = Literal[
    "plain",
    "bold",
    "dim",
    "cyan",
    "yellow",
    "red",
    "green",
    "status",
    "success",
    "warning",
    "bold red",
    "bold cyan",
]


class OutputPort(Protocol):
    """core/io 可调用的输出能力；实现方负责实际的终端排版。"""

    def message(self, text: str, category: MessageCategory) -> None:
        """输出一条带状态横幅的消息。"""

    def line(self, text: str, style: LineStyle = "plain") -> None:
        """输出一行纯文本（不解析行内标记）。"""

    def segments(self, parts: Sequence[tuple[str, LineStyle]]) -> None:
        """输出由多段样式文本组成的一行。"""

    def panel_kv(
        self,
        label: str,
        value: str,
        *,
        value_style: str = "",
        label_style: str = "bold cyan",
    ) -> None:
        """输出一行「标签 ······ 值」面板行。"""

    def separator(self) -> None:
        """输出编译检测报告前的分隔线。"""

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
        """输出一轮编译检测报告。"""


class NullOutput:
    """不需要终端输出的调用方（测试、纯计算）使用的空实现。"""

    def message(self, text: str, category: MessageCategory) -> None:
        pass

    def line(self, text: str, style: LineStyle = "plain") -> None:
        pass

    def segments(self, parts: Sequence[tuple[str, LineStyle]]) -> None:
        pass

    def panel_kv(
        self,
        label: str,
        value: str,
        *,
        value_style: str = "",
        label_style: str = "bold cyan",
    ) -> None:
        pass

    def separator(self) -> None:
        pass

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
        pass


NULL_OUTPUT = NullOutput()
