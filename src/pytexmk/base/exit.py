"""PyTeXMK 生命周期管理：统一退出流程。"""
import sys

from pytexmk.base.console import console
from pytexmk.base.errors import (
    EXIT_COMPILE_FAILED,
    EXIT_CONFIG_ERROR,
    EXIT_ERROR,
    EXIT_OK,
    EXIT_PROJECT_NOT_FOUND,
    EXIT_REPORT_FAILED,
)
from pytexmk.base.i18n import set_language

_ = set_language("lifecycle")

# 退出码 → 简短原因说明（国际化，仅当 exit_code != EXIT_OK 时打印）
_EXIT_REASONS: dict[int, str] = {
    EXIT_ERROR: _("PyTeXMK 遇到错误，已退出"),
    EXIT_PROJECT_NOT_FOUND: _("未找到指定的子项目，已退出"),
    EXIT_CONFIG_ERROR: _("配置文件错误，已退出"),
    EXIT_COMPILE_FAILED: _("编译失败，已退出"),
    EXIT_REPORT_FAILED: _("报告导出失败，已退出"),
}


def exit_pytexmk(exit_code: int = EXIT_OK) -> None:
    """以指定退出码终止 PyTeXMK 进程。

    退出码 != 0 时打印一行红色原因说明；exit_code == 0（正常完成）时静默退出。
    """
    if exit_code != EXIT_OK:
        reason = _EXIT_REASONS.get(exit_code, _("PyTeXMK 已异常退出"))
        try:
            console.print(f"[bold red]{reason}[/bold red]")
        except Exception:
            print(reason, file=sys.stderr)
    sys.exit(exit_code)

