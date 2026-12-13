"""报告导出失败文案：stderr 上同时给出原因与缺失路径。"""

from pathlib import Path

from pytexmk.cli.cli_report import _print_report_error
from pytexmk.core.reporting.reports import ReportExportResult


def test_error_and_missing_paths_both_reach_stderr(capsys):
    result = ReportExportResult(
        json_path=Path("report.json"),
        missing=["report.json"],
        error="权限不足",
    )

    _print_report_error(result)

    err = capsys.readouterr().err
    assert "pytexmk: 报告导出失败: 权限不足" in err
    assert "pytexmk: 缺少/未写入: report.json" in err


def test_each_missing_path_gets_its_own_line(capsys):
    result = ReportExportResult(missing=["a.json", "a.md"], error="写入中断")

    _print_report_error(result)

    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(lines) == 3
    assert "a.json" in lines[1] and "a.md" in lines[2]
