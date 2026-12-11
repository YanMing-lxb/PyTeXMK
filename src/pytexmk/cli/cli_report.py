"""``-r`` 报告入口：只读最近一次编译日志，生成 JSON + Markdown 报告。

语义约定：

* 不触发编译，也不在找不到日志时生成空报告；
* JSON 由 PyTeXLogs 解析 ``Auxiliary/<jobname>.log`` 生成；
* Markdown 报告只读取这份 JSON 再生成；
* 路径固定，不提供参数或配置项；
* 成功退出 0；缺日志按一般错误退出；JSON 或 Markdown 写失败退出 ``9``。
"""

import sys
from pathlib import Path

from ..base.console import console
from ..base.exit import EXIT_ERROR, EXIT_REPORT_FAILED, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import panel_kv, print_message
from ..core.reporting.diagnostics import ReportWriteError, generate_report_from_latest_log
from ..core.reporting.reports import ReportExportResult, export_report
from .state import WorkflowState

_ = set_language("cli_workflow")


def _print_report_error(result: ReportExportResult) -> None:
    """把导出失败写到 stderr：给人看清路径与原因。"""
    print(f"pytexmk: 报告导出失败: {result.error}", file=sys.stderr)
    for path in result.missing:
        print(f"pytexmk: 缺少/未写入: {path}", file=sys.stderr)


def _report_rel(path: Path | str) -> str:
    """报告路径相对项目根显示；项目外路径退回原样。"""
    root = Path.cwd().resolve()
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except (OSError, ValueError):
        return str(path)


def handle(state: WorkflowState) -> None:
    """为 ``-r`` 生成报告；不进入编译流程。"""
    jobname = state.project.output_name
    if not jobname:
        console.print(
            "[bold red]" + _("无法确定主文件，不能定位最近一次编译日志") + "[/bold red]"
        )
        exit_pytexmk(EXIT_ERROR)

    try:
        json_path, reason = generate_report_from_latest_log(
            state.project.auxdir,
            jobname,
            root_file=f"{state.project.project_name}.tex",
        )
    except ReportWriteError as exc:
        console.print(str(exc), style="bold red", markup=False)
        exit_pytexmk(EXIT_REPORT_FAILED)
    if json_path is None:
        console.print(
            "[bold red]"
            + _("无法从最近一次编译日志生成报告: %(r)s") % {"r": reason}
            + "[/bold red]"
        )
        exit_pytexmk(EXIT_ERROR)

    md_path = Path(state.project.auxdir) / f"{jobname}.pytexmk-report.md"
    result = export_report(json_path, md_path)
    if not result.ok:
        _print_report_error(result)
        exit_pytexmk(EXIT_REPORT_FAILED)

    print_message(_("诊断报告已生成"), "success")
    panel_kv(_("JSON 报告"), _report_rel(json_path), value_style="dim")
    panel_kv(_("Markdown 报告"), _report_rel(result.md_path), value_style="dim")
