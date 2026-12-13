"""Core/io 与终端展示之间的最小语义输出端口。

这一层只定义"发生了什么"，不定义颜色、面板或 Rich 样式；CLI 侧负责映射。
core/io 不应直接 import ``rich`` 或 ``base.console`` / ``base.messages``。
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

MessageCategory = Literal["additional", "running", "success", "warning", "error"]
MessageLevel = Literal["plain", "muted", "accent", "success", "warning", "error"]


@dataclass(frozen=True, slots=True)
class CompileReport:
    """一轮编译检测的领域结果；不含任何终端样式。"""

    round_index: int
    next_extra_compilations: int
    total_compilations: int
    dims: dict[str, int]
    max_extra: int
    compiled_program: str = ""
    reached_limit: bool = False
    stop_reason: str = ""


class OutputPort(Protocol):
    """core/io 可调用的输出能力；实现方负责实际的终端排版。"""

    def message(self, text: str, category: MessageCategory) -> None:
        """输出一条带状态横幅的消息。"""

    def line(self, text: str, level: MessageLevel = "plain") -> None:
        """输出一行纯文本（不解析行内标记）。"""

    def stream_line(self, text: str, level: MessageLevel = "plain") -> None:
        """输出一段子进程实时回显；显示层可按日志宽度折行，不落盘、不回写日志文件。"""

    def command(self, prefix: str, rows: Sequence[str]) -> None:
        """输出一条已折行的外部命令；前缀与命令行的样式由实现方决定。"""

    def separator(self) -> None:
        """输出编译检测报告前的分隔线。"""

    def compile_report(self, report: CompileReport) -> None:
        """输出一轮编译检测报告。"""


class NullOutput:
    """不需要终端输出的调用方（测试、纯计算）使用的空实现。"""

    def message(self, text: str, category: MessageCategory) -> None:
        pass

    def line(self, text: str, level: MessageLevel = "plain") -> None:
        pass

    def stream_line(self, text: str, level: MessageLevel = "plain") -> None:
        pass

    def command(self, prefix: str, rows: Sequence[str]) -> None:
        pass

    def separator(self) -> None:
        pass

    def compile_report(self, report: CompileReport) -> None:
        pass


NULL_OUTPUT = NullOutput()
