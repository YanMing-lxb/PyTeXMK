"""诊断展示层：把 core 返回的纯文本块落到终端。"""

from rich.text import Text

from ..base.console import console
from ..core.diagnostics import LogSummary
from ..core.diagnostics import report_failure as _analyze_failure
from ..core.diagnostics import report_summary as _analyze_summary


def report_failure(
    jobname: str,
    auxdir: str,
    root_file: str | None,
    translate_fn=None,
    *,
    write_report: bool = False,
    report_path: str | None = None,
) -> LogSummary:
    """分析失败日志并显示失败摘要。"""
    summary = _analyze_failure(
        jobname,
        auxdir,
        root_file,
        translate_fn,
        write_report=write_report,
        report_path=report_path,
    )
    if summary.failure_block:
        _print_block(summary.failure_block)
    return summary


def report_summary(
    jobname: str,
    auxdir: str,
    root_file: str | None,
    translate_fn=None,
    *,
    write_report: bool = False,
    report_path: str | None = None,
    capture: bool = False,
    include_summary_command: bool = True,
) -> LogSummary:
    """分析成功摘要并按既有版式显示；``capture=True`` 只返回面板用的文本块。"""
    summary = _analyze_summary(
        jobname,
        auxdir,
        root_file,
        translate_fn,
        write_report=write_report,
        report_path=report_path,
        capture=capture,
        include_summary_command=include_summary_command,
    )
    if not capture and summary.display_block:
        _print_block(summary.display_block)
    return summary


def _print_block(block: str) -> None:
    """逐行输出纯文本块，保留原有换行与行宽。"""
    for line in block.split("\n"):
        console.print(Text(line))
