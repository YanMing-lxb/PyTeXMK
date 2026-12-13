"""诊断展示层：把 core 的结构化分析结果渲染成终端文本。"""

import io
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from rich.text import Text

from ..base.console import console
from ..base.i18n import set_language
from ..base.terminal_layout import get_text_len, total_len
from ..core.reporting import diagnostics as _diagnostics
from ..core.reporting.diagnostics import LogSummary, parsed_logs
from ..core.reporting.diagnostics import analyze_failure as _analyze_failure
from ..core.reporting.diagnostics import analyze_summary as _analyze_summary

_ = set_language("diagnostics")

MAX_FAILURE_ERRORS = 5
#: 成功摘要里**每个「等级 × 类别」分组**最多展示的警告条数。
MAX_SUCCESS_WARNINGS = 3


@dataclass
class _FailurePlan:
    """失败诊断的行计划：集中做 unavailable/无条目/有条目/截断/指针/页脚分支。

    console 彩色 sink 与 plain 纯文本 sink 只按本计划落地，不再各自判分支。
    """

    summary: LogSummary
    kind: str  # no_log / log_pointer / entries / no_entries
    notice: list[str] = field(default_factory=list)
    entries: list = field(default_factory=list)
    truncated_line: str | None = None
    overflow_cmd: str | None = None
    actual_log: str = ""
    log_path: Path = field(default_factory=Path)
    footer_errors: bool = False


@dataclass
class _SummaryPlan:
    """成功摘要的行计划：notice → 警告分组 → 折叠命令 → 排版计数 → 页脚。"""

    summary: LogSummary
    notice: list[str] = field(default_factory=list)
    warnings: list = field(default_factory=list)
    typesetting_n: int = 0
    summary_cmd: str | None = None
    footer: bool = False


def _group_render_kwargs(
    *,
    jobname: str,
    root_file: str | None,
    max_entries: int | None,
    show_context: bool,
) -> dict:
    """两个分组 sink（plain / console）共用的 ``print_summary`` 选项。

    sink 专属项（``sink`` / ``stream`` / ``console``）由各自调用点补齐，避免
    两边各抄一份宽度、语言、提示样式与上下文开关。
    """
    return {
        "jobname": jobname,
        "root_file": root_file,
        "text_len_fn": get_text_len,
        "language": _diagnostics.hint_language(),
        "width": total_len,
        "max_entries": max_entries,
        "show_hints": True,
        "hint_style": "brief",
        "show_footer": False,
        "show_context": show_context,
    }


def _print_groups_colored(
    summary: LogSummary,
    entries,
    *,
    jobname: str,
    root_file: str | None,
    max_entries: int | None = None,
    show_context: bool = False,
) -> None:
    """把分组交给共享控制台渲染（保留库自带颜色）。

    控制台由调用方显式注入：库不再有模块级全局缓存槽位，传入 MK 共享
    Console 后，分组 markup 直接落到该控制台；纯文本投稿路径走独立的
    :func:`_render_groups`（PlainSink）。
    """
    from pytexlogs import print_summary

    print_summary(
        parsed_logs(summary, entries),
        console=console,
        sink="console",
        use_logger=False,
        non_quiet=True,
        stream=None,
        **_group_render_kwargs(
            jobname=jobname,
            root_file=root_file,
            max_entries=max_entries,
            show_context=show_context,
        ),
    )


def report_failure(
    jobname: str,
    auxdir: str,
    root_file: str | None,
    translate_fn=None,
    *,
    write_report: bool = False,
    report_path: str | None = None,
    step_status: dict[str, str] | None = None,
    captured_outputs: dict[str, str] | None = None,
) -> LogSummary:
    """分析失败日志并显示失败摘要。"""
    summary = _analyze_failure(
        jobname,
        auxdir,
        root_file,
        translate_fn,
        write_report=write_report,
        report_path=report_path,
        step_status=step_status,
        captured_outputs=captured_outputs,
    )
    _render_failure_console(_build_failure_plan(summary))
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
        _render_summary_console(
            _build_summary_plan(
                summary, include_summary_command=include_summary_command
            )
        )
    return summary


def render_diagnostics_notice(summary: LogSummary) -> list[str]:
    """诊断不完整时给出显式提示，避免把“读不到/解析失败”显示成“零警告”。

    文案与失败步骤/结局口径全部由库 :func:`format_diagnostic_notice` 按报告
    ``pipeline`` 元数据生成，MK 不再维护第二套 notice 模板与 i18n 文案。
    无报告回链（如纯结构化占位）时返回空列表。
    """
    report = getattr(summary, "_report", None)
    if report is None:
        return []
    from pytexlogs import format_diagnostic_notice

    return format_diagnostic_notice(report, language=_diagnostics.hint_language())


def _build_failure_plan(summary: LogSummary) -> _FailurePlan:
    log_path = Path(summary.log_path) if summary.log_path else Path("")
    actual_log = summary.log_file or ""
    notice = render_diagnostics_notice(summary)
    entries = summary.failure_entries

    if summary.source == "unavailable" and not entries:
        # ``available`` 由 ``source`` 推导（见 ``_apply_pipeline_meta``），二者恒一致，
        # 这里只剩“有日志指针 / 没有”两种情况，不再单列“可用但无条目”的第三分支。
        if not actual_log:
            return _FailurePlan(summary, "no_log", notice=notice, log_path=log_path)
        return _FailurePlan(
            summary, "log_pointer", notice=notice, actual_log=actual_log, log_path=log_path
        )

    truncated_line: str | None = None
    if not entries:
        if summary.truncated:
            truncated_line = _(
                "日志在写出 PDF 前就结束了，编译进程可能被中断"
                "（临时目录不可写、PDF 被占用或进程被结束）"
            )
    overflow_cmd: str | None = None
    if entries and len(entries) > MAX_FAILURE_ERRORS:
        overflow_cmd = _pytexlogs_command("export", log_path, "--format", "json")

    return _FailurePlan(
        summary,
        "entries" if entries else "no_entries",
        notice=notice,
        entries=entries,
        truncated_line=truncated_line,
        overflow_cmd=overflow_cmd,
        actual_log=actual_log,
        log_path=log_path,
        footer_errors=bool(entries),
    )


def _render_failure_console(plan: _FailurePlan) -> None:
    summary = plan.summary

    if plan.kind == "no_log":
        for line in [_("无法生成失败诊断：未找到可读的编译日志。"), *plan.notice]:
            console.print(Text(line))
        return

    if plan.kind == "log_pointer":
        console.print(Text(_("无法生成失败诊断，请直接查看日志: ") + plan.actual_log))
        for line in plan.notice:
            console.print(Text(line))
        return

    if plan.entries:
        console.print(Text(_("编译失败，发现 %(n)s 个错误") % {"n": len(plan.entries)}))
        for line in plan.notice:
            console.print(Text(line))
        _print_groups_colored(
            summary,
            plan.entries[:MAX_FAILURE_ERRORS],
            jobname=summary.jobname,
            root_file=summary.root_file,
            show_context=True,
        )
        if plan.overflow_cmd:
            console.print(
                Text(
                    "  "
                    + _("… 还有 %(n)s 个错误（用 %(cmd)s 查看全部）")
                    % {
                        "n": len(plan.entries) - MAX_FAILURE_ERRORS,
                        "cmd": plan.overflow_cmd,
                    }
                )
            )
    else:
        console.print(Text(_("编译失败，但日志里没有解析出 error 条目")))
        for line in plan.notice:
            console.print(Text(line))
        if plan.truncated_line:
            console.print(Text(plan.truncated_line))

    if plan.actual_log:
        console.print(Text(_("完整日志: ") + plan.actual_log))
        console.print(Text(_("排查入口: ") + _pytexlogs_command("check", plan.actual_log)))
    if plan.footer_errors:
        console.print(Text(_print_footer(has_errors=True)))


def _groups_fold(summary: LogSummary, entries, max_entries: int) -> bool:
    """库的分组渲染是否真会折叠：折叠按「等级 × 类别」组各自的条数计。

    库在每组超过 ``max_entries`` 时才打「… 还有 N 条（--max-entries 0）」，
    所以不能拿条目总数比较——4 条警告分散在 3 个组时一条也没被折叠，仍然
    提示“完整摘要”只会让用户以为漏了内容。类别直接从 ``ParsedLog.category``
    读取，不复制库的分类规则。
    """
    counts: dict[tuple[str, str], int] = {}
    for plog in parsed_logs(summary, entries):
        category = str(getattr(plog, "category", "") or "compile")
        for entry in getattr(plog, "entries", ()):
            level = getattr(getattr(entry, "level", None), "value", "")
            key = (str(level), category)
            counts[key] = counts.get(key, 0) + 1
    return any(total > max_entries for total in counts.values())


def _build_summary_plan(
    summary: LogSummary,
    *,
    include_summary_command: bool,
    notice: list[str] | None = None,
) -> _SummaryPlan:
    """成功摘要行计划；``notice`` 已算好时直接复用，避免报告链接被二次解析。"""
    if notice is None:
        notice = render_diagnostics_notice(summary)
    warnings = summary.warning_entries
    summary_cmd: str | None = None
    if include_summary_command and warnings and _groups_fold(
        summary, warnings, MAX_SUCCESS_WARNINGS
    ):
        summary_cmd = _pytexlogs_command(
            "summary", summary.log_path, "--max-entries", "0"
        )
    return _SummaryPlan(
        summary,
        notice=notice,
        warnings=warnings,
        typesetting_n=len(summary.typesetting_entries),
        summary_cmd=summary_cmd,
        footer=bool(summary.warn_total),
    )


def _summary_trailing_lines(plan: _SummaryPlan) -> list[str]:
    """命令折叠行与排版提示行；plain/console 共用同一套文案与缩进。"""
    lines: list[str] = []
    if plan.summary_cmd:
        lines.append(
            "  " + _("完整摘要: %(cmd)s") % {"cmd": plan.summary_cmd}
        )
    if plan.typesetting_n:
        lines.append(
            "  "
            + _("另有 %(n)s 条排版提示（多为 Overfull/Underfull box）")
            % {"n": plan.typesetting_n}
        )
    return lines


def _render_summary_plain(plan: _SummaryPlan) -> list[str]:
    summary = plan.summary
    lines: list[str] = list(plan.notice)
    if plan.warnings:
        rendered = _render_groups(
            summary,
            plan.warnings,
            jobname=summary.jobname,
            root_file=summary.root_file,
            max_entries=MAX_SUCCESS_WARNINGS,
            stream=io.StringIO(),
        )
        if rendered.strip():
            lines.append(rendered.strip("\n"))
    lines.extend(_summary_trailing_lines(plan))
    return lines


def _render_summary_console(plan: _SummaryPlan) -> None:
    summary = plan.summary
    for line in plan.notice:
        console.print(Text(line))
    if plan.warnings:
        _print_groups_colored(
            summary,
            plan.warnings,
            jobname=summary.jobname,
            root_file=summary.root_file,
            max_entries=MAX_SUCCESS_WARNINGS,
        )
    for line in _summary_trailing_lines(plan):
        console.print(Text(line))
    if plan.footer:
        # 成功摘要只展开警告分组；有 ERROR 条目时页脚必须按“先修错误”的口径，
        # 否则“只剩排版/字体警告可继续”的结论会与真实错误数矛盾。
        console.print(Text(_print_footer(has_errors=bool(summary.errors))))


def render_warning_block(summary: LogSummary, *, notice: list[str] | None = None) -> str:
    """生成 curated 面板块：notice + 警告分组 + 命令折叠行 + 排版提示，不含页脚。

    ``notice`` 由调用方预先算好时传入，避免同一份诊断报告在面板与面板块里
    各解析一次；不传则按需现算。
    """
    plan = _build_summary_plan(summary, include_summary_command=True, notice=notice)
    return "\n".join(line for line in _render_summary_plain(plan) if line)


def _render_groups(
    summary: LogSummary,
    entries,
    *,
    jobname: str,
    root_file: str | None,
    max_entries: int | None = None,
    stream=None,
    show_context: bool = False,
) -> str:
    """用 PyTeXLogs 的 ``==== 汇总 ====`` + ``+-- [分类]`` 版式渲染条目。

    返回剥色纯文本；交互彩色分组走 :func:`_print_groups_colored` 直接落控制台。
    ``stream`` 必须由调用方传入 ``io.StringIO()``：plain sink 在 ``stream=None``
    时会退回库自己的控制台，分组就会绕过本函数的返回值直接打印两遍。
    """
    from pytexlogs import format_summary_plain, print_summary

    summary_render = print_summary(
        parsed_logs(summary, entries),
        sink="plain",
        use_logger=False,
        non_quiet=True,
        stream=stream,
        **_group_render_kwargs(
            jobname=jobname,
            root_file=root_file,
            max_entries=max_entries,
            show_context=show_context,
        ),
    )
    return format_summary_plain(summary_render)


def _print_footer(*, has_errors: bool) -> str:
    """返回 pytexlogs 的统一页脚文本（文案只由库维护一份）。"""
    from pytexlogs import format_footer

    return format_footer(has_errors=has_errors, language=_diagnostics.hint_language())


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
