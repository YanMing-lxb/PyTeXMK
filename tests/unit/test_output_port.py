"""输出端口的语义测试：core 只描述要显示什么，不负责 Rich 排版。"""

from pytexmk.base.output import NULL_OUTPUT, CompileReport
from pytexmk.cli.selection_view import report
from pytexmk.core.project import MainFileOperation, MainFileSelection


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

    def stream_line(self, text: str, style: str = "plain") -> None:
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

    selection = MainFileOperation().get_main_file("main", "main", ["main"], {})
    report(selection, output=output)

    assert selection == MainFileSelection("main", "args")
    assert output.segment_lines == [
        [("通过命令行命令指定待编译主文件为: ", "plain"), ("main", "bold cyan")]
    ]


def test_main_file_selection_view_preserves_all_sources():
    cases = [
        (MainFileSelection("main", "args"), "", "main"),
        (MainFileSelection("main", "single"), "", "main.tex"),
        (MainFileSelection("main", "magic_root"), "", "main.tex"),
        (MainFileSelection("main", "default_name"), "fallback", "main.tex"),
    ]
    for selection, default_file, value in cases:
        output = RecordingOutput()
        report(selection, default_file=default_file, output=output)
        assert output.segment_lines[0][0][1] == "plain"
        assert output.segment_lines[0][1] == (value, "bold cyan")


def test_null_output_accepts_every_port_call():
    NULL_OUTPUT.message("ignored", "running")
    NULL_OUTPUT.line("ignored", "muted")
    NULL_OUTPUT.stream_line("ignored", "muted")
    NULL_OUTPUT.command("运行命令: ", ["xelatex main"])
    NULL_OUTPUT.separator()
    NULL_OUTPUT.compile_report(
        CompileReport(
            round_index=1,
            next_extra_compilations=0,
            total_compilations=1,
            dims={},
            max_extra=1,
        )
    )
