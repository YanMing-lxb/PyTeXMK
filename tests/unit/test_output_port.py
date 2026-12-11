"""输出端口的语义测试：core 只描述要显示什么，不负责 Rich 排版。"""

from pytexmk.base.output import NULL_OUTPUT
from pytexmk.core.project import MainFileOperation


class RecordingOutput:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []
        self.lines: list[tuple[str, str]] = []
        self.segment_lines: list[list[tuple[str, str]]] = []
        self.separators = 0
        self.reports: list[dict] = []

    def message(self, text: str, category: str) -> None:
        self.messages.append((text, category))

    def line(self, text: str, style: str = "plain") -> None:
        self.lines.append((text, style))

    def segments(self, parts) -> None:
        self.segment_lines.append(list(parts))

    def panel_kv(self, label: str, value: str, **_kwargs) -> None:
        self.segment_lines.append([(label, "plain"), (value, "plain")])

    def separator(self) -> None:
        self.separators += 1

    def compile_report(self, **kwargs) -> None:
        self.reports.append(kwargs)


def test_main_file_selection_is_reported_as_structured_segments():
    output = RecordingOutput()

    name = MainFileOperation().get_main_file(
        "main", "main", ["main"], {}, output=output
    )

    assert name == "main"
    assert output.segment_lines == [
        [("通过命令行命令指定待编译主文件为: ", "plain"), ("main", "bold cyan")]
    ]


def test_null_output_accepts_every_port_call():
    NULL_OUTPUT.message("ignored", "running")
    NULL_OUTPUT.line("ignored", "dim")
    NULL_OUTPUT.segments([("ignored", "plain")])
    NULL_OUTPUT.panel_kv("label", "value")
    NULL_OUTPUT.separator()
    NULL_OUTPUT.compile_report(
        round_index=1,
        next_extra_compilations=0,
        total_compilations=1,
        dims={},
        max_extra=1,
    )
