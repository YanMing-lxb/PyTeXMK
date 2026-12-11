"""诊断展示层：把 core 的结构化分析结果渲染成终端文本。"""

import io
import shutil
import sys
from pathlib import Path

from rich.text import Text

from ..base.console import console
from ..base.i18n import set_language
from ..base.layout import get_text_len, total_len
from ..core.reporting import diagnostics as _diagnostics
from ..core.reporting.diagnostics import LogSummary, parsed_logs
from ..core.reporting.diagnostics import analyze_failure as _analyze_failure
from ..core.reporting.diagnostics import analyze_summary as _analyze_summary

_ = set_language("diagnostics")

MAX_FAILURE_ERRORS = 5
#: 成功摘要里**每个「等级 × 类别」分组**最多展示的警告条数。
MAX_SUCCESS_WARNINGS = 3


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
    block = render_failure_block(summary)
    if block:
        _print_block(block)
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
    """分析成功摘要并按既有版式显示；``capture=True`` 只返回结构化结果。"""
    summary = _analyze_summary(
        jobname,
        auxdir,
        root_file,
        translate_fn,
        write_report=write_report,
        report_path=report_path,
    )
    if not capture:
        block = render_summary_block(summary, include_summary_command=include_summary_command)
        if block:
            _print_block(block)
    return summary


def render_failure_block(summary: LogSummary) -> str:
    """把失败摘要渲染成既有版式的纯文本块。"""
    log_path = Path(summary.log_path) if summary.log_path else Path("")
    if summary.source == "unavailable" and not summary.failure_entries:
        if summary.available:
            return ""
        return _("无法生成失败诊断，请直接查看日志: ") + str(log_path)

    entries = summary.failure_entries
    block: list[str] = []
    if entries:
        block.append(_("编译失败，发现 %(n)s 个错误") % {"n": len(entries)})
        rendered = _print_failure_groups(
            entries[:MAX_FAILURE_ERRORS],
            jobname=summary.jobname,
            root_file=summary.root_file,
        )
        if rendered:
            block.append(rendered)
        if len(entries) > MAX_FAILURE_ERRORS:
            block.append(
                "  "
                + _("… 还有 %(n)s 个错误（用 %(cmd)s 查看全部）")
                % {
                    "n": len(entries) - MAX_FAILURE_ERRORS,
                    "cmd": _pytexlogs_command("export", log_path, "--format", "json"),
                }
            )
    else:
        block.append(_("编译失败，但日志里没有解析出 error 条目"))
        if summary.truncated:
            block.append(
                _("日志在写出 PDF 前就结束了，编译进程可能被中断（临时目录不可写、PDF 被占用或进程被结束）")
            )

    block.append(_("完整日志: ") + str(log_path))
    block.append(_("排查入口: ") + _pytexlogs_command("check", log_path, "--open"))
    if entries:
        block.append(_print_footer(has_errors=True))
    return "\n".join(line for line in block if line)


def render_summary_block(
    summary: LogSummary,
    *,
    include_summary_command: bool = True,
) -> str:
    """把成功摘要渲染成 standalone 展示块（含页脚）。"""
    if not summary.warn_total:
        return ""
    display = _summary_lines(summary, include_summary_command=include_summary_command)
    display.append(_print_footer(has_errors=False))
    return "\n".join(line for line in display if line)


def render_warning_block(summary: LogSummary) -> str:
    """生成 curated 面板块：只含分组与排版提示，不含页脚。"""
    return "\n".join(
        line
        for line in _summary_lines(summary, include_summary_command=True)
        if line
    )


def _summary_lines(summary: LogSummary, *, include_summary_command: bool) -> list[str]:
    lines: list[str] = []
    warnings = summary.warning_entries
    if warnings:
        rendered = _render_groups(
            warnings,
            jobname=summary.jobname,
            root_file=summary.root_file,
            max_entries=MAX_SUCCESS_WARNINGS,
            stream=io.StringIO(),
        )
        lines.append(rendered.strip("\n"))
        if include_summary_command and len(warnings) > MAX_SUCCESS_WARNINGS:
            lines.append(
                "  "
                + _("完整摘要: %(cmd)s")
                % {
                    "cmd": _pytexlogs_command(
                        "summary", summary.log_path, "--max-entries", "0"
                    )
                }
            )
    if summary.typesetting_entries:
        lines.append(
            "  "
            + _("另有 %(n)s 条排版提示（多为 Overfull/Underfull box）")
            % {"n": len(summary.typesetting_entries)}
        )
    return lines


def _render_groups(
    entries,
    *,
    jobname: str,
    root_file: str | None,
    max_entries: int | None = None,
    stream=None,
) -> str:
    """用 PyTeXLogs 的 ``==== 汇总 ====`` + ``+-- [分类]`` 版式渲染条目。"""
    from pytexlogs import print_summary

    return print_summary(
        parsed_logs(entries),        use_logger=False,
        non_quiet=True,
        show_hints=True,
        jobname=jobname,
        root_file=root_file,
        text_len_fn=get_text_len,
        language=_diagnostics.hint_language(),
        width=total_len,
        max_entries=max_entries,
        stream=stream,
        hint_style="brief",
        show_footer=False,
    )


def _print_groups(
    entries,
    *,
    jobname: str,
    root_file: str | None,
    max_entries: int | None = None,
) -> str:
    return _render_groups(
        entries,
        jobname=jobname,
        root_file=root_file,
        max_entries=max_entries,
        stream=io.StringIO(),
    ).strip("\n")


def _print_failure_groups(entries, *, jobname: str, root_file: str | None) -> str:
    return _print_groups(entries, jobname=jobname, root_file=root_file)


def _print_footer(*, has_errors: bool) -> str:
    """返回 pytexlogs 的统一页脚文本（文案只由库维护一份）。"""
    from pytexlogs import format_footer

    lang = _diagnostics.hint_language()
    try:
        return format_footer(has_errors=has_errors, language=lang)
    except TypeError:
        # pytexlogs < 0.6.6 没有 language 参数：改走上下文语言，仍复用库的
        # 内置中英对照表，不在本模块另存一份英文文案。
        from pytexlogs import set_summary_language

        set_summary_language(lang)
        return format_footer(has_errors=has_errors)


def _quote_command_arg(value: str) -> str:
    """命令行参数加引号：空白与常见 shell 元字符都要包住，避免路径被拆断。"""
    if any(ch in value for ch in ' \t&|<>^()'):
        return f'"{value}"'
    return value


def _pytexlogs_command(subcmd: str, log_path: Path | str, *options: str) -> str:
    """拼一条可执行的 PyTeXLogs 命令。

    ``pytexlogs`` 不在 PATH 时（uv 虚拟环境未激活、onedir 分发等）回退
    ``"<当前解释器>" -m pytexlogs``，保证排查入口仍然可执行；冻结分发没有
    独立解释器可用，保持原提示。含空格/元字符的路径加引号。
    """
    path = _quote_command_arg(str(log_path))
    if shutil.which("pytexlogs"):
        prefix = ["pytexlogs"]
    elif not getattr(sys, "frozen", False):
        prefix = [_quote_command_arg(sys.executable), "-m", "pytexlogs"]
    else:
        prefix = ["pytexlogs"]
    return " ".join([*prefix, subcmd, path, *options])


def _print_block(block: str) -> None:
    """逐行输出纯文本块，保留原有换行与行宽。"""
    for line in block.split("\n"):
        console.print(Text(line))
