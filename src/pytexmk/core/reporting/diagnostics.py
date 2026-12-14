"""编译失败/成功后的可执行诊断（PyTeXMK 侧展示层）。

它把 PyTeXLogs 的「日志条目 + 可执行建议（hint）」翻译成终端上真正有用的两段：

* 失败时：按 ``[E]`` + ``+-- [分类]`` 分组列出最多 5 条错误，每条后跟
  ``↳ 建议`` 与安装/排查命令，末尾给出日志文件指针，告诉用户“完整日志在哪”。
* 成功时：同一套 ``==== 警告汇总 ====`` + ``+-- [分类]`` 分组版式（PyTeXLogs
  的 ``print_summary``），每个分组最多 3 条，避免几十条 overfull 淹没结论；
  被折叠的条目由库统一给出“还有 N 条”。

为什么单独一个模块：``compile.py`` 里只该有“跑哪个程序”，不该夹杂
终端排版；这里只负责展示，日志解析与建议规则全部由 PyTeXLogs 提供。

``--json`` 模式复用同一次解析结果：``LogSummary.issues`` 带上 ``file``/``line``/
``text``，供编辑器插件或 CI 直接跳到出错行，不必再解析人类可读输出。
"""

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pytexmk.base.i18n import hint_language, set_language

from .pytexlogs_config import project_config_kwargs

_ = set_language("diagnostics")

logger = logging.getLogger(__name__)

#: ``--json`` 载荷里最多带多少条问题条目；全量请配合 ``--report`` 导出。
MAX_JSON_ISSUES = 20

def _base_pipeline_options() -> dict[str, Any]:
    """归一配置并带上 MK 显式语言/版本，供纯解析与编排写盘入口共用。

    配置 ``lang`` 若被归一进 ``language`` 必须先剥离：``**kwargs`` 与显式
    ``language`` 构成重复关键字会直接 TypeError，不能靠后置覆盖。
    """
    config_kwargs = project_config_kwargs()
    config_kwargs.pop("language", None)
    config_kwargs["language"] = hint_language()
    config_kwargs["caller_version"] = _version_string()
    return config_kwargs


def _run_pipeline(
    *,
    jobname: str,
    auxdir: str,
    root_file: str | None,
    translate_fn=None,
    write_report: bool = False,
    report_path: str | None = None,
    include_references: bool = True,
    step_status: dict[str, str] | None = None,
    captured_outputs: dict[str, str] | None = None,
):
    """调用 PyTeXLogs（0.6.7）的 ``run_pipeline``；终端打印关闭，摘要由本模块排版。

    ``include_references=False`` 用于每次构建的快速路径：PyTeXMK 不展示引用
    变更，构建期跑引用跟踪只会白付 aux/bcf 扫描成本，还会把 diff 基线提前
    消费掉，导致随后 ``-r`` 报告的 references 变更恒为空。
    """
    from pytexlogs import run_pipeline

    return run_pipeline(
        jobname=jobname,
        auxdir=auxdir,
        root_file=root_file,
        ref_translate_fn=translate_fn,
        print_terminal=False,  # 摘要由本模块排版，避免重复打印
        write_report_file=write_report,
        report_path=report_path,
        include_references=include_references,
        step_status=step_status,
        captured_outputs=captured_outputs,
        **_base_pipeline_options(),
    )


def _version_string() -> str:
    try:
        from pytexmk.base.version import __version__

        return __version__
    except ImportError:
        return "unknown"


def _sorted_rows(report) -> list[tuple[Any, Any]]:
    """遍历报告全部条目，按库统一排序键（严重度 → 文件 → 行号）排序并保留工具上下文。

    遍历与排序键由库 :meth:`ParsedPipelineReport.iter_sorted_entries` 提供，
    本层不再自建 level→序号表或排序键。
    """
    return list(report.iter_sorted_entries())


def _by_level(rows, level) -> list[Any]:
    """从 ``(tool, entry)`` 行里挑出指定等级的条目（保留既有排序）。"""
    from pytexlogs import LogLevel

    wanted = LogLevel(level) if not isinstance(level, LogLevel) else level
    return [entry for _tool, entry in rows if entry.level == wanted]


def _entry_hint(entry, *, jobname: str, root_file: str | None, tool_name: str | None = None):
    """按条目取 PyTeXLogs 建议，并把 jobname/主文件上下文填进命令。

    ``tool_name`` 传给 0.6.2 的作用域参数：同一条文本在不同工具下含义不同
    （Biber 的 ``WARN -`` 不该命中 LaTeX 警告规则），不传会退化成全库匹配。
    """
    from pytexlogs import hint_for_entry

    return hint_for_entry(
        entry,
        jobname=jobname,
        root_file=root_file,
        language=hint_language(),
        tool_name=tool_name,
    )


def parsed_logs(summary: LogSummary, entries: list[Any]) -> list:
    """把选中条目按工具分组，转成库摘要渲染器要的 ``ParsedLog``。

    子集投影由库 :meth:`ParsedPipelineReport.parsed_logs` 完成：按条目归属工具
    过滤、只还原子集条目，``rule_id`` / ``metrics`` / ``context`` 等字段不再由
    MK 手写重建。成功摘要与失败摘要共用这一份转换，差别只在挑哪些条目、折叠多少。
    """
    report = getattr(summary, "_report", None)
    if report is None:
        return []
    return report.parsed_logs(entries=entries)


def _issues_for(entries: list[Any], *, max_entries: int = MAX_JSON_ISSUES) -> list[dict[str, Any]]:
    """把选中的条目压成 ``--json`` 最小定位视图。

    字段口径（level/file/line/text + 可选 rule_id、正文单行归一、按严重度排序
    后截断）全部由库 :func:`report_to_issues` 统一；本层不再手工挑字段、单行化，
    也不在展示路径重跑 hint 兜底——rule_id 由报告构造阶段预填。
    """
    from pytexlogs import report_to_issues

    return report_to_issues(entries, max_entries=max_entries)


def analyze_failure(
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
    """分析编译失败日志，只返回计数、issues 与条目，不生成终端文本。"""
    from pytexlogs import ConfigError, ParseError

    log_path = Path(auxdir) / f"{jobname}.log"
    try:
        report = _run_pipeline(
            jobname=jobname,
            auxdir=auxdir,
            root_file=root_file,
            translate_fn=translate_fn,
            write_report=write_report,
            report_path=report_path,
            include_references=False,
            step_status=step_status,
            captured_outputs=captured_outputs,
        )
    except (ConfigError, ParseError, OSError):
        logger.debug(_("失败诊断生成失败"), exc_info=True)
        return LogSummary(
            available=False,
            source="unavailable",
            jobname=jobname,
            root_file=root_file,
            log_path=str(log_path),
            diagnostics_complete=False,
        )

    from pytexlogs import LogLevel

    entries = _by_level(_sorted_rows(report), LogLevel.ERROR)
    summary = LogSummary(
        errors=len(entries),
        issues=_issues_for(entries),
        jobname=jobname,
        root_file=root_file,
        log_path=str(log_path),
    )
    _apply_pipeline_meta(summary, report)
    summary._report = report
    summary.failure_entries = entries
    _apply_report_status(summary, report)
    return summary


@dataclass
class LogSummary:
    """一次成功摘要的计数结果（``--fail-on`` 需要按级别区分）。"""

    errors: int = 0
    warnings: int = 0
    typesetting: int = 0
    #: ``--json`` 用的条目级定位（最多 ``MAX_JSON_ISSUES`` 条，error 在前）
    issues: list[dict[str, Any]] = field(default_factory=list)
    #: PyTeXLogs 实际写出的报告路径；未请求写盘或写入失败时为 ``None``。
    report_path: str | None = None
    #: 报告写盘失败原因，成功时为 ``None``。
    report_error: str | None = None
    #: 本次诊断是否真的可用。日志缺失/为空，或 0.6.6 明确报告解析不完整时
    #: 为 ``False``；此时所有计数都是 0，但**不代表构建无警告**——门禁与缓存
    #: 必须据此拒绝放行。
    available: bool = True
    #: 诊断来源：``log`` = 现场解析；``unavailable`` = 日志不可用。
    source: str = "log"
    #: 本次分析的日志上下文，供 CLI 展示层渲染使用。
    jobname: str = ""
    root_file: str | None = None
    log_path: str = ""
    #: 实际存在的主日志路径（``pipeline.log_file``）；只有 captured_outputs 时为空。
    log_file: str = ""
    #: 按严重度排序后的原始条目；展示层据此渲染分组，不在这里拼文本。
    failure_entries: list[Any] = field(default_factory=list)
    warning_entries: list[Any] = field(default_factory=list)
    typesetting_entries: list[Any] = field(default_factory=list)
    #: 失败日志是否停在写出 PDF 之前的中间状态（0.6.6 的 pipeline.outcome）。
    truncated: bool = False
    #: 0.6.6 的流水线元数据：诊断是否完整、解析失败明细与构建结局。
    diagnostics_complete: bool | None = None
    parse_failures: list[Any] = field(default_factory=list)
    outcome: str = "unknown"
    outcome_detail: str = ""
    #: 本次分析对应的库报告（内部回链，供视图层子集投影；不序列化、不对外暴露）。
    _report: Any = None

    @property
    def warn_total(self) -> int:
        """警告 + 排版提示，仅用于判断"要不要打印摘要"。

        ``--fail-on`` 的判定请分别看 ``warnings`` / ``typesetting``：0.6.0 起
        TYPESET 明确是"提示"，不再计入 ``--fail-on warning``。
        """
        return self.warnings + self.typesetting


def _apply_pipeline_meta(summary: LogSummary, report) -> LogSummary:
    """从 ``report.pipeline`` 读取可用性、完整性与构建结局。

    可用性/完整性直接读库 ``PipelineMeta.is_available`` / ``is_complete`` 派生
    属性，口径由库统一维护；这里不再自行探测日志文件，也不读取旧版
    ``custom_fields``。
    """
    pipeline = getattr(report, "pipeline", None)
    complete = getattr(pipeline, "diagnostics_complete", None)
    summary.available = bool(getattr(pipeline, "is_available", False)) and bool(
        getattr(pipeline, "is_complete", False)
    )
    summary.source = "log" if summary.available else "unavailable"
    summary.diagnostics_complete = complete
    summary.parse_failures = list(getattr(pipeline, "parse_failures", []) or [])
    summary.outcome = str(getattr(pipeline, "outcome", "unknown") or "unknown")
    summary.outcome_detail = str(getattr(pipeline, "outcome_detail", "") or "")
    summary.log_file = str(getattr(pipeline, "log_file", "") or "")
    if summary.log_file:
        summary.log_path = summary.log_file
    summary.truncated = summary.outcome == "truncated"
    return summary


class ReportWriteError(OSError):
    """无法持久化诊断 JSON。"""


def _default_report_path(auxdir: str | Path, jobname: str) -> Path:
    """PyTeXLogs 默认 JSON 报告路径；文件名模板由库 ``REPORT_FILENAME_TEMPLATE`` 单点维护。"""
    from pytexlogs import REPORT_FILENAME_TEMPLATE

    return Path(auxdir) / REPORT_FILENAME_TEMPLATE.format(jobname=jobname)


def generate_report_from_latest_log(
    auxdir: str | Path,
    jobname: str,
    root_file: str | None = None,
) -> tuple[Path | None, str | None]:
    """从最近一次编译日志生成 PyTeXLogs 默认 JSON 报告（不触发编译）。

    返回 ``(JSON 路径, 失败原因)``。日志不存在或解析失败时返回原因，
    写盘失败时抛出 ``ReportWriteError``。写盘策略由库编排入口
    :func:`run_persisted_report` 承担：日志可用才原子写盘，不可用则保留磁盘上
    已有的旧报告；MK 不再手动预检写盘，成功判据统一读 ``report_write.ok``。

    引用跟踪在这里刻意保持开启：构建路径已跳过 refs（见 ``_run_pipeline``），
    ``-r`` 是引用变更 diff 的唯一消费者，基线由上一次 ``-r``/独立 CLI 留下。
    """
    from pytexlogs import ConfigError, ParseError, run_persisted_report

    log_path = Path(auxdir) / f"{jobname}.log"
    report_path = _default_report_path(auxdir, jobname)
    try:
        report = run_persisted_report(
            jobname=jobname,
            auxdir=str(auxdir),
            root_file=root_file,
            ref_translate_fn=set_language("diagnostics"),
            print_terminal=False,
            include_references=True,
            write_report_file=True,
            report_path=report_path,
            **_base_pipeline_options(),
        )
    except OSError as exc:
        raise ReportWriteError(f"{type(exc).__name__}: {exc}") from exc
    except (ConfigError, ParseError) as exc:
        return None, f"{type(exc).__name__}: {exc}"

    if not report.is_available:
        pipeline = getattr(report, "pipeline", None)
        actual_log = str(getattr(pipeline, "log_file", "") or log_path)
        return None, _("未找到可读的编译日志: %(log)s") % {"log": actual_log}

    write = getattr(report, "report_write", None)
    if write is not None and getattr(write, "ok", False):
        return Path(write.path), None
    error = getattr(write, "error", None)
    raise ReportWriteError(f"{_('报告写入失败')}: {error or report_path}")


def _apply_report_status(summary: LogSummary, report) -> LogSummary:
    """把 0.6.6 报告里的 ``report.report_write`` 抄到 ``LogSummary``。

    写盘结果现在是公开字段 ``ReportWriteResult(attempted=..., path=...,
    error=...)``；以 ``ok`` 作为唯一成功判据，避免 path 与 error 组合的边界
    误判。调用方据此决定是否向用户宣称“报告已生成”。
    """
    write = getattr(report, "report_write", None)
    if write is not None and getattr(write, "ok", False):
        summary.report_path = getattr(write, "path", None) or None
        summary.report_error = None
    else:
        summary.report_path = None
        summary.report_error = getattr(write, "error", None) or None
    return summary


def analyze_summary(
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
    """分析编译成功日志，只返回计数、issues 与条目，不生成终端文本。

    ``step_status`` / ``captured_outputs`` 与 :func:`analyze_failure` 保持同一
    契约：即使 LaTeX 主流程成功，也能把外部工具（biber、makeindex）的失败
    上下文带进摘要，而不是只能从 ``.log`` 猜。
    """
    from pytexlogs import ConfigError, LogLevel, ParseError

    log_path = Path(auxdir) / f"{jobname}.log"
    try:
        report = _run_pipeline(
            jobname=jobname,
            auxdir=auxdir,
            root_file=root_file,
            translate_fn=translate_fn,
            write_report=write_report,
            report_path=report_path,
            include_references=False,
            step_status=step_status,
            captured_outputs=captured_outputs,
        )
    except (ConfigError, ParseError, OSError):
        logger.debug(_("成功摘要生成失败"), exc_info=True)
        return LogSummary(
            available=False,
            source="unavailable",
            jobname=jobname,
            root_file=root_file,
            log_path=str(log_path),
            diagnostics_complete=False,
        )

    rows = _sorted_rows(report)
    errors = _by_level(rows, LogLevel.ERROR)
    warnings = _by_level(rows, LogLevel.WARNING)
    typesetting = _by_level(rows, LogLevel.TYPESET)
    counts = LogSummary(
        errors=len(errors),
        warnings=len(warnings),
        typesetting=len(typesetting),
        jobname=jobname,
        root_file=root_file,
        log_path=str(log_path),
    )
    # 没有日志时计数必然全零：必须让调用方看到 available=False，
    # 否则 --fail-on / --report 会把“读不到诊断”当成“没有警告”。
    _apply_pipeline_meta(counts, report)
    counts._report = report
    counts.issues = _issues_for(errors + warnings)
    counts.warning_entries = warnings
    counts.typesetting_entries = typesetting
    _apply_report_status(counts, report)
    return counts
