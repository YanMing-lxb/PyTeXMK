"""诊断展示层回归：0.6.6 报告模型、上下文建议、警告也显示建议。"""

from pathlib import Path

from pytexlogs import (
    LineKind,
    LogEntry,
    ParsedPipelineReport,
    ParseFailure,
    PipelineMeta,
    RenderLine,
    RenderSummary,
    ReportWriteResult,
    ToolResultReport,
    level_from_value,
)

from pytexmk.base.console import get_text_len
from pytexmk.cli import diagnostics_view
from pytexmk.core.reporting import diagnostics

# 0.6.6 的 diagnose 展示层契约：等级顺序取自库、hint 带 tool_name 作用域、
# JSON issue 带稳定 rule_id、报告路径以 report.report_write 为准、摘要宽度跟随 78 列横幅。


def _entry(level, text, *, file="main.tex", line=1):
    return LogEntry(level=level_from_value(level), text=text, file=file, line=line)


def _tool(*entries, tool_name="xelatex", category="compile", importance="high"):
    return ToolResultReport(
        tool_name=tool_name,
        category=category,
        importance=importance,
        entries=list(entries),
    )


def _report(*entries, tool_name="xelatex", pipeline=None):
    return ParsedPipelineReport(
        jobname="main",
        root_file="main.tex",
        pipeline=pipeline
        or PipelineMeta(
            log_available=True,
            diagnostics_complete=True,
            outcome="ok",
        ),
        tool_results=[_tool(*entries, tool_name=tool_name)] if entries else [],
    )


def test_run_pipeline_uses_pytexlogs_050_kwargs(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    result = diagnostics._run_pipeline(
        jobname="main",
        auxdir="Build",
        root_file="main.tex",
        translate_fn=str,
        write_report=True,
        report_path="Build/report.json",
    )

    assert result is not None
    assert captured["write_report_file"] is True
    assert captured["report_path"] == "Build/report.json"
    assert "report" not in captured  # 旧参数名不再出现


def test_iter_entries_sorts_by_level_file_and_line():
    report = _report(
        _entry("warning", "w-late", line=9),
        _entry("error", "e-b", line=20),
        _entry("error", "e-a", line=2),
    )

    rows = diagnostics._sorted_rows(report)

    assert [row[1].text for row in rows] == ["e-a", "e-b", "w-late"]


def test_entry_hint_fills_jobname_and_root_file():
    entry = _entry(
        "error",
        "LaTeX Warning: Citation `foo' on page 1 undefined on input line 10.",
    )

    hint = diagnostics._entry_hint(entry, jobname="main", root_file="main.tex")

    assert hint is not None
    assert "biber main" in hint.commands
    assert "bibtex main" in hint.commands


def test_report_summary_shows_hint_for_warning(monkeypatch, capsys):
    warning = _entry(
        "warning",
        "LaTeX Warning: Citation `foo' on page 1 undefined on input line 10.",
    )
    report = _report(warning)
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "en")

    summary = diagnostics_view.report_summary("main", "Build", "main.tex")

    out = capsys.readouterr().out
    assert summary.warn_total == 1
    assert "引用键" not in out  # 英文 locale 下不应混入中文建议
    assert "Citation key `foo` is undefined" in out
    assert "biber main" not in out
    # 页脚文案统一由 pytexlogs 维护（format_footer(language=...)）。
    assert "Next step: Check the warnings above" in out


def test_report_failure_uses_pytexlogs_grouped_layout(monkeypatch, capsys, tmp_path):
    """失败摘要走 PyTeXLogs 的 ``[E]`` + ``+-- [分类]`` 分组版式。"""
    entry = _entry("error", "! Undefined control sequence.", file="main.tex", line=10)
    entry.error_pos_text = "\\badcmd"
    report = _report(entry, tool_name="lualatex")
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    summary = diagnostics_view.report_failure("main", str(tmp_path), "main.tex")

    out = capsys.readouterr().out
    assert summary.errors == 1
    assert "[E]" in out
    assert "+-- [一般编译]" in out
    assert "✗" not in out  # 旧版手写列表不再出现
    assert "↳" in out  # 分组版式仍保留可执行建议
    # 0.6.3 起版式宽度可配：横幅必须与 PyTeXMK 自己的 78 列分隔线同宽，
    # 不能落回库默认的 74 列（按显示列数比较，中文按 2 列）。
    banner = next(line for line in out.splitlines() if "错误汇总" in line)
    assert get_text_len(banner) == diagnostics_view.total_len


def test_failure_groups_passes_total_len_width(monkeypatch):
    """0.6.3 的 ``print_summary(width=)`` 必须显式收到 PyTeXMK 的横幅宽度。"""
    captured = {}

    def fake_print_summary(logs, **kwargs):
        captured["logs"] = logs
        captured.update(kwargs)
        return RenderSummary()

    monkeypatch.setattr("pytexlogs.print_summary", fake_print_summary)
    entry = _entry("error", "! Undefined control sequence.")
    entry.error_pos_text = "\\badcmd"
    report = _report(entry)
    summary = diagnostics.LogSummary(jobname="main", root_file="main.tex")
    summary._report = report

    diagnostics_view._render_groups(
        summary,
        [entry],
        jobname="main",
        root_file="main.tex",
        show_context=True,
    )

    assert captured["width"] == diagnostics_view.total_len
    assert captured["show_hints"] is True
    assert captured["show_context"] is True
    assert len(captured["logs"]) == 1

def test_report_summary_uses_pytexlogs_grouped_layout(monkeypatch, capsys, tmp_path):
    """成功摘要也走 ``==== 警告汇总 ====`` + ``+-- [分类]`` 分组版式。

    PyTeXMK 不再自己手写 ``! file:line`` 紧凑列表：两套版式会让同一次编译的
    警告长得不一样，用户也无法把输出和 ``pytexlogs summary`` 对照。
    """
    warnings = [
        _entry("warning", f"LaTeX Warning: Reference `r{i}' undefined on input line {i}.", line=i)
        for i in range(1, diagnostics_view.MAX_SUCCESS_WARNINGS + 3)
    ]
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: _report(*warnings))
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    diagnostics_view.report_summary("main", str(tmp_path), "main.tex")

    out = capsys.readouterr().out
    assert "警告汇总" in out
    assert "+-- [一般编译]" in out
    assert "↳" in out  # 分组版式仍保留可执行建议
    assert "提示：" not in out  # 旧版自写的“提示：N 个警告”不再出现
    # 横幅宽度必须和 PyTeXMK 的 78 列分隔线一致，不能落回库默认的 74 列。
    banner = next(line for line in out.splitlines() if "警告汇总" in line)
    assert get_text_len(banner) == diagnostics_view.total_len


def test_report_summary_colored_group_uses_shared_console(monkeypatch):
    """交互式分组走无 stream 的 rich 分支，颜色 markup 保留到共享控制台。

    回归：历史上分组被写进 StringIO，库只回剥掉 markup 的纯文本，整块退化为单色。
    """
    captured = {}

    def fake_print_summary(logs, **kwargs):
        captured.update(kwargs)
        return RenderSummary()

    monkeypatch.setattr("pytexlogs.print_summary", fake_print_summary)
    warnings = [_entry("warning", "LaTeX Warning: undefined reference", line=1)]
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: _report(*warnings))
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    diagnostics_view.report_summary("main", "Build", "main.tex")

    # 无 stream：库走共享控制台（彩色），而不是 StringIO 纯文本分支；
    # 控制台由调用方显式注入，不再借用库的私有缓存槽位。
    assert captured["stream"] is None
    assert captured["console"] is not None
    assert captured["sink"] == "console"


def test_report_summary_passes_max_entries_per_group(monkeypatch):
    """折叠上限通过 0.6.3 的 ``max_entries=`` 交给库，而不是在本地截断条目。"""
    captured = {}

    def fake_print_summary(logs, **kwargs):
        captured["logs"] = logs
        captured.update(kwargs)
        return RenderSummary()

    monkeypatch.setattr("pytexlogs.print_summary", fake_print_summary)
    warnings = [_entry("warning", f"LaTeX Warning: Reference `r{i}' undefined on input line {i}.", line=i)
                for i in range(1, 5)]
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: _report(*warnings))

    diagnostics_view.report_summary("main", "Auxiliary", "main.tex")

    assert captured["max_entries"] == diagnostics_view.MAX_SUCCESS_WARNINGS
    assert captured["width"] == diagnostics_view.total_len
    assert captured["show_hints"] is True
    # 条目全量交给库（组标题里的计数才是真实总数），折叠由 max_entries 负责。
    assert sum(len(plog.entries) for plog in captured["logs"]) == len(warnings)


def _multi_category_report(*tools):
    return ParsedPipelineReport(
        jobname="main",
        root_file="main.tex",
        pipeline=PipelineMeta(
            log_available=True,
            diagnostics_complete=True,
            outcome="ok",
        ),
        tool_results=list(tools),
    )


def test_summary_command_needs_an_actually_folded_group(monkeypatch, capsys):
    """4 条警告分散在 2 个组时一条也没被折叠，不能提示“完整摘要”。

    回归：旧口径用“警告总数 > 3”判断，会把 3+1 的分布误判成需要折叠。
    """
    compile_entries = [
        _entry("warning", f"LaTeX Warning: Reference `r{i}' undefined on input line {i}.", line=i)
        for i in (1, 2, 3)
    ]
    bib_entries = [_entry("warning", "LaTeX Warning: Citation `k1' undefined", line=9)]
    report = _multi_category_report(
        _tool(*compile_entries, tool_name="xelatex", category="compile"),
        _tool(*bib_entries, tool_name="biber", category="bib"),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    diagnostics_view.report_summary("main", "Build", "main.tex")

    out = capsys.readouterr().out
    assert "警告汇总" in out
    assert "完整摘要" not in out


def test_summary_command_appears_when_one_group_folds(monkeypatch, capsys):
    """单组超过上限时库会折叠，MK 才补一条可直接执行的完整摘要命令。"""
    warnings = [
        _entry("warning", f"LaTeX Warning: Reference `r{i}' undefined on input line {i}.", line=i)
        for i in range(1, diagnostics_view.MAX_SUCCESS_WARNINGS + 2)
    ]
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: _report(*warnings))
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    diagnostics_view.report_summary("main", "Build", "main.tex")

    assert "完整摘要" in capsys.readouterr().out


def test_success_footer_reflects_error_count(monkeypatch, capsys):
    """退出码 0 但日志有 ERROR 时，页脚必须给“先修错误”的口径。"""
    report = _report(
        _entry("error", "! Package foo Error: bad thing.", line=3),
        _entry("warning", "LaTeX Warning: There were undefined references.", line=4),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    diagnostics_view.report_summary("main", "Build", "main.tex")

    out = capsys.readouterr().out
    assert "先修" in out


def test_truncated_outcome_is_surfaced(monkeypatch):
    """0.6.6 的 pipeline.outcome == "truncated" 直接驱动展示层提示。"""
    report = _report(
        _entry("error", "! Emergency stop.", line=1),
        pipeline=PipelineMeta(
            log_available=True,
            diagnostics_complete=True,
            outcome="truncated",
            outcome_detail="[1",
        ),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)

    summary = diagnostics.analyze_failure("main", "Build", "main.tex")

    assert summary.truncated is True
    assert summary.outcome == "truncated"
    assert summary.outcome_detail == "[1"


def test_incomplete_diagnostics_is_not_trusted(monkeypatch):
    """0.6.6 的 diagnostics_complete=False 不能被当成“零警告”放行。"""
    report = _report(
        _entry("warning", "LaTeX Warning: undefined reference"),
        pipeline=PipelineMeta(
            log_available=True,
            diagnostics_complete=False,
            parse_failures=["latex parser failed"],
        ),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)

    summary = diagnostics.analyze_summary("main", "Build", "main.tex")

    assert summary.available is False
    assert summary.diagnostics_complete is False
    assert summary.parse_failures == ["latex parser failed"]


def test_iter_entries_follows_pytexlogs_severity_order():
    """0.6.1 起 INFO 在 TYPESET 之前，展示层不能再写死旧顺序。"""
    report = _report(
        _entry("typesetting", "t-1", line=3),
        _entry("font", "f-1", line=4),
        _entry("info", "i-1", line=2),
        _entry("error", "e-1", line=1),
    )

    rows = diagnostics._sorted_rows(report)

    assert [row[1].text for row in rows] == ["e-1", "i-1", "t-1", "f-1"]


def test_report_summary_counts_typesetting_by_name(monkeypatch):
    """TYPESET 只计入 typesetting，不再靠枚举序号猜测。"""
    report = _report(
        _entry("info", "i-1"),
        _entry("typesetting", "t-1"),
        _entry("font", "f-1"),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)
    summary = diagnostics.analyze_summary("main", "Build", "main.tex")

    assert summary.typesetting == 1
    assert summary.warnings == 0
    assert summary.errors == 0


def test_entry_hint_forwards_tool_name_scope(monkeypatch):
    """0.6.2 的 hint 按工具作用域匹配，展示层必须把 tool_name 透传下去。"""
    captured = {}

    def fake_hint_for_entry(entry, **kwargs):
        captured.update(kwargs)
        return None

    monkeypatch.setattr("pytexlogs.hint_for_entry", fake_hint_for_entry)

    diagnostics._entry_hint(
        _entry("warning", "WARN - something"),
        jobname="main",
        root_file="main.tex",
        tool_name="biber",
    )

    assert captured["tool_name"] == "biber"
    assert captured["jobname"] == "main"


def test_issues_for_carries_entry_rule_id():
    """JSON issue 原样带条目的稳定 rule_id，编辑器据此映射规则而不依赖文案。"""
    entry = _entry("error", "! Undefined control sequence.")
    entry.error_pos_text = "\\badcmd"
    entry.rule_id = "undefined_control"

    issue = diagnostics._issues_for([entry])[0]

    assert issue["rule_id"] == "undefined_control"
    assert issue["level"] == "error"


def test_issues_for_omits_rule_id_when_entry_has_none():
    entry = _entry("warning", "普通警告：没有任何规则命中")

    issue = diagnostics._issues_for([entry])[0]

    assert "rule_id" not in issue


def test_log_summary_reports_actual_report_path(monkeypatch):
    report = ParsedPipelineReport(
        tool_results=[],
        pipeline=PipelineMeta(log_available=True, diagnostics_complete=True),
        report_write=ReportWriteResult(
            attempted=True,
            path="Build/main.pytexlogs-report.json",
        ),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)

    summary = diagnostics.analyze_summary("main", "Build", "main.tex")

    assert summary.report_path == "Build/main.pytexlogs-report.json"
    assert summary.report_error is None


def test_log_summary_surfaces_report_write_error(monkeypatch):
    """0.6.6 写盘失败记录在 report.report_write.error，必须显式暴露。"""
    report = ParsedPipelineReport(
        tool_results=[],
        pipeline=PipelineMeta(log_available=True, diagnostics_complete=True),
        report_write=ReportWriteResult(
            attempted=True,
            error="OSError: disk full",
        ),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)

    summary = diagnostics.analyze_summary("main", "Build", "main.tex")

    assert summary.report_path is None
    assert summary.report_error == "OSError: disk full"


def test_log_summary_does_not_trust_path_without_ok(monkeypatch):
    """只有 path 没有成功标记时不能宣称报告已生成。"""
    report = ParsedPipelineReport(
        tool_results=[],
        pipeline=PipelineMeta(log_available=True, diagnostics_complete=True),
        report_write=ReportWriteResult(attempted=False, path="Build/ghost.json"),
    )
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: report)

    summary = diagnostics.analyze_summary("main", "Build", "main.tex")

    assert summary.report_path is None


def test_report_summary_capture_collects_block_without_printing(monkeypatch, capsys, tmp_path):
    """``capture=True``：不直打控制台，面板归位由 ``render_warning_block`` 提供。"""
    warnings = [_entry("warning", "LaTeX Warning: undefined reference", line=1)]
    monkeypatch.setattr(diagnostics, "_run_pipeline", lambda **kwargs: _report(*warnings))
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")

    def fake_print_summary(logs, **kwargs):
        kwargs["stream"].write("GROUP_LINE")
        return RenderSummary(
            lines=[RenderLine(markup="GROUP_LINE", plain="GROUP_LINE", kind=LineKind.ENTRY)]
        )

    monkeypatch.setattr("pytexlogs.print_summary", fake_print_summary)

    summary = diagnostics_view.report_summary(
        "main", str(tmp_path), "main.tex", capture=True
    )

    assert "GROUP_LINE" in diagnostics_view.render_warning_block(summary)
    # capture 模式不向共享控制台写分组（面板稍后在后处理段统一落位）。
    assert capsys.readouterr().out == ""


def test_incomplete_summary_is_not_rendered_as_zero_warnings():
    pipeline = PipelineMeta(
        log_available=False,
        diagnostics_complete=False,
        outcome="truncated",
        outcome_detail="日志尾部被截断",
        parse_failures=[
            ParseFailure(step="biber", error_type="", message="blg 解析失败")
        ],
    )
    summary = diagnostics.LogSummary(
        available=False,
        source="unavailable",
        diagnostics_complete=False,
        outcome_detail="日志尾部被截断",
    )
    summary._report = _report(pipeline=pipeline)

    block = diagnostics_view.render_warning_block(summary)

    assert "诊断不完整" in block
    assert "下一步" not in block  # 不完整时不要给出“无警告”的误导页脚


def test_complete_summary_without_warnings_stays_empty():
    summary = diagnostics.LogSummary(available=True, diagnostics_complete=True)

    assert diagnostics_view.render_warning_block(summary) == ""


def test_failure_groups_request_context(monkeypatch):
    captured = {}

    def fake_print_summary(logs, **kwargs):
        captured.update(kwargs)
        return RenderSummary()

    monkeypatch.setattr("pytexlogs.print_summary", fake_print_summary)
    entry = _entry("error", "! Runaway argument?", line=3)
    entry.context = ["See the LaTeX manual for explanation."]
    report = _report(entry)
    summary = diagnostics.LogSummary(jobname="main", root_file="main.tex")
    summary._report = report

    diagnostics_view._render_groups(
        summary, [entry], jobname="main", root_file="main.tex", show_context=True
    )

    assert captured["show_context"] is True


def test_failure_plan_uses_actual_log_file():
    summary = diagnostics.LogSummary(
        available=True,
        diagnostics_complete=True,
        failure_entries=[],
        log_path="Build/main.log",
        log_file="Build/actual.log",
        source="log",
    )

    plan = diagnostics_view._build_failure_plan(summary)

    assert plan.actual_log == "Build/actual.log"
    assert plan.log_path == Path("Build/main.log")


def test_incomplete_warning_block_keeps_notice_for_panel():
    pipeline = PipelineMeta(log_available=False, diagnostics_complete=False)
    summary = diagnostics.LogSummary(
        available=False,
        source="unavailable",
        diagnostics_complete=False,
    )
    summary._report = _report(pipeline=pipeline)

    assert "诊断不完整" in diagnostics_view.render_warning_block(summary)
