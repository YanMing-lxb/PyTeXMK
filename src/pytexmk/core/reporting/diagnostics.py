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

_ = set_language("diagnostics")

logger = logging.getLogger(__name__)

#: ``--json`` 载荷里最多带多少条问题条目；全量请配合 ``--report`` 导出。
MAX_JSON_ISSUES = 20

#: 配置降级提示只打一次：一次构建可能多次调用 ``_run_pipeline``。
_CONFIG_DEGRADED_REPORTED = False

#: 与 PyTeXLogs ``config._discover`` 一致的配置来源文件名。
_DEDICATED_CONFIG = "pytexlogs.toml"
_PYPROJECT = "pyproject.toml"
_PYPROJECT_SECTION = "[tool.pytexlogs]"


def _has_pytexlogs_config() -> bool:
    """当前项目是否存在 pytexlogs 配置；发现顺序与 PyTeXLogs 保持一致。"""
    try:
        current = Path.cwd().resolve()
    except OSError:
        return False
    for parent in (current, *current.parents):
        if (parent / _DEDICATED_CONFIG).is_file():
            return True
        pyproject = parent / _PYPROJECT
        if pyproject.is_file():
            try:
                text = pyproject.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                text = ""
            if _PYPROJECT_SECTION in text:
                return True
        if (parent / ".git").exists():
            break
    return False


def _warn_config_unsupported() -> None:
    """旧版 pytexlogs 读不到配置时提示一次，避免过滤规则“神秘失效”。"""
    global _CONFIG_DEGRADED_REPORTED
    if _CONFIG_DEGRADED_REPORTED or not _has_pytexlogs_config():
        return
    _CONFIG_DEGRADED_REPORTED = True
    logger.warning(
        "检测到 pytexlogs 项目配置，但当前 pytexlogs 版本不支持读取；"
        "构建诊断将按默认规则，升级到 0.6.6 及以上后 ignore/lang/width 才会生效"
    )


def _project_config_kwargs() -> dict[str, Any]:
    """读取 pytexlogs 项目配置，转成 ``run_pipeline`` 的显式参数。

    让 ``pytexlogs.toml`` / ``[tool.pytexlogs]`` 的 ignore/lang/width 与独立
    CLI 一样作用于构建诊断，避免同一项目两套过滤结果。配置不可用（旧版
    pytexlogs 未导出入口、文件损坏等）降级为默认行为，不阻断构建。
    """
    try:
        from pytexlogs import load_config
    except ImportError:
        # pytexlogs < 0.6.6 未导出配置入口：保持库默认，但别让配置静默失效。
        _warn_config_unsupported()
        return {}
    try:
        config = load_config()
    except Exception as exc:
        logger.warning("pytexlogs 项目配置不可用，按默认行为诊断: %s", exc)
        return {}
    for warning in config.warnings:
        logger.warning("%s", warning)
    kwargs: dict[str, Any] = {}
    if config.ignore:
        kwargs["ignore_specs"] = config.ignore
    if config.lang:
        kwargs["language"] = config.lang
    if config.width:
        kwargs["summary_width"] = config.width
    return kwargs


def _run_pipeline(
    *,
    jobname: str,
    auxdir: str,
    root_file: str | None,
    translate_fn=None,
    write_report: bool = False,
    report_path: str | None = None,
    include_references: bool = True,
):
    """调用 PyTeXLogs（>=0.6.5）的 ``run_pipeline``；终端打印关闭，摘要由本模块排版。

    ``include_references=False`` 用于每次构建的快速路径：PyTeXMK 不展示引用
    变更，构建期跑引用跟踪只会白付 aux/bcf 扫描成本，还会把 diff 基线提前
    消费掉，导致随后 ``-r`` 报告的 references 变更恒为空。
    """
    from pytexlogs import run_pipeline

    return run_pipeline(
        jobname=jobname,
        auxdir=auxdir,
        root_file=root_file,
        pytexmk_version=_version_string(),
        ref_tracker_translate_fn=translate_fn,
        print_terminal=False,  # 摘要由本模块排版，避免重复打印
        write_report_file=write_report,
        report_path=report_path,
        include_references=include_references,
        **_project_config_kwargs(),
    )


def _version_string() -> str:
    try:
        from pytexmk.base.version import __version__

        return __version__
    except Exception:
        return "unknown"


def _level_name(entry) -> str:
    """条目等级统一成字符串（``LogLevel`` 与报告里的 ``level`` 字符串通用）。"""
    level = getattr(entry, "level", "info")
    return str(getattr(level, "value", level))


def _severity(entry) -> int:
    """按 PyTeXLogs 的 ``LogLevel.severity`` 取排序键（0 最严重）。

    等级顺序由库统一维护（``ERROR < WARNING < INFO < TYPESET < FONT <
    GRAPHIC < PAGE``），本模块不再自建 level→序号表：0.5 时代的
    ``{"typesetting": 2, "info": 3}`` 与 0.6.1 起的口径正好相反。
    """
    from pytexlogs import level_from_value

    return level_from_value(_level_name(entry)).severity


def _iter_entries(report):
    """遍历报告中的全部条目（按 ``LogLevel.severity``、文件行号排序）。"""
    rows = []
    for tool in getattr(report, "tool_results", []) or []:
        for entry in getattr(tool, "entries", []) or []:
            rows.append((_severity(entry), entry, tool))
    rows.sort(
        key=lambda row: (
            row[0],
            str(getattr(row[1], "file", "")),
            int(getattr(row[1], "line", 0) or 0),
        )
    )
    return rows


def _tool_name(tool) -> str | None:
    """取条目所属工具名，用于把 hint 限定在该工具的提示表内。"""
    return getattr(tool, "tool_name", None) or None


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


def parsed_logs(entries) -> list:
    """把条目按工具分组，转成 PyTeXLogs 摘要渲染器要的 ``ParsedLog``。

    0.6.5 的 ``ToolResultReport.to_parsed_log(entries=...)`` 负责无损转换：
    ``rule_id``、``metrics``、``context`` 等字段不再由 PyTeXMK 手写重建。
    成功摘要与失败摘要共用这一份转换，差别只在挑哪些条目、折叠多少。
    """
    grouped: dict[int, tuple[Any, list[Any]]] = {}
    for _rank, entry, tool in entries:
        key = id(tool)
        if key not in grouped:
            grouped[key] = (tool, [])
        grouped[key][1].append(entry)
    return [
        tool.to_parsed_log(entries=selected)
        for tool, selected in grouped.values()
    ]


def _entry_issue(
    entry,
    *,
    jobname: str | None = None,
    root_file: str | None = None,
    tool_name: str | None = None,
) -> dict[str, Any]:
    """把一条日志条目压成 ``--json`` 里的最小定位信息。

    ``text`` 压成单行：JSON 消费方（编辑器插件/CI 注释）按一行渲染，
    多行原样塞进去只会让 ``file:line: text`` 被拆散。
    ``rule_id`` 是 PyTeXLogs 0.6.2 给机器消费方的稳定规则标识（文案会变、id 不变），
    没命中任何规则时不写该键，保持旧载荷形态。
    """
    text = " ".join(str(getattr(entry, "text", "") or "").split())
    issue = {
        "level": _level_name(entry),
        "file": str(getattr(entry, "file", "") or ""),
        "line": int(getattr(entry, "line", 0) or 0),
        "text": text,
    }
    # 0.6.5 的 ReportEntry 自带解析器给出的稳定 rule_id；优先原样保留，
    # 只有旧报告/测试替身没有该字段时才回退到 hint 匹配。
    rule_id = str(getattr(entry, "rule_id", "") or "")
    if not rule_id and jobname:
        hint = _entry_hint(
            entry,
            jobname=jobname,
            root_file=root_file,
            tool_name=tool_name,
        )
        rule_id = str(getattr(hint, "rule_id", "") or "") if hint is not None else ""
    if rule_id:
        issue["rule_id"] = rule_id
    return issue


def analyze_failure(
    jobname: str,
    auxdir: str,
    root_file: str | None,
    translate_fn=None,
    *,
    write_report: bool = False,
    report_path: str | None = None,
) -> LogSummary:
    """分析编译失败日志，只返回计数、issues 与条目，不生成终端文本。"""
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
        )
    except Exception:
        logger.debug("失败诊断生成失败", exc_info=True)
        return LogSummary(
            available=False,
            source="unavailable",
            jobname=jobname,
            root_file=root_file,
            log_path=str(log_path),
            diagnostics_complete=False,
        )

    entries = [row for row in _iter_entries(report) if _level_name(row[1]) == "error"]
    summary = LogSummary(
        errors=len(entries),
        issues=[
            _entry_issue(
                entry,
                jobname=jobname,
                root_file=root_file,
                tool_name=_tool_name(tool),
            )
            for _rank, entry, tool in entries[:MAX_JSON_ISSUES]
        ],
        jobname=jobname,
        root_file=root_file,
        log_path=str(log_path),
    )
    _apply_pipeline_meta(summary, report)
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
    #: 本次诊断是否真的可用。日志缺失/为空，或 0.6.5 明确报告解析不完整时
    #: 为 ``False``；此时所有计数都是 0，但**不代表构建无警告**——门禁与缓存
    #: 必须据此拒绝放行。
    available: bool = True
    #: 诊断来源：``log`` = 现场解析；``unavailable`` = 日志不可用。
    source: str = "log"
    #: 本次分析的日志上下文，供 CLI 展示层渲染使用。
    jobname: str = ""
    root_file: str | None = None
    log_path: str = ""
    #: 按严重度排序后的原始条目；展示层据此渲染分组，不在这里拼文本。
    failure_entries: list[Any] = field(default_factory=list)
    warning_entries: list[Any] = field(default_factory=list)
    typesetting_entries: list[Any] = field(default_factory=list)
    #: 失败日志是否停在写出 PDF 之前的中间状态（0.6.5 的 pipeline.outcome）。
    truncated: bool = False
    #: 0.6.5 的流水线元数据：诊断是否完整、解析失败明细与构建结局。
    diagnostics_complete: bool | None = None
    parse_failures: list[Any] = field(default_factory=list)
    outcome: str = "unknown"
    outcome_detail: str = ""

    @property
    def warn_total(self) -> int:
        """警告 + 排版提示，仅用于判断"要不要打印摘要"。

        ``--fail-on`` 的判定请分别看 ``warnings`` / ``typesetting``：0.6.0 起
        TYPESET 明确是"提示"，不再计入 ``--fail-on warning``。
        """
        return self.warnings + self.typesetting


def _apply_pipeline_meta(summary: LogSummary, report) -> LogSummary:
    """从 0.6.5 的 ``report.pipeline`` 读取可用性、完整性与构建结局。

    ``log_available`` 在 0.6.5 新报告中明确为 ``True``/``False``；
    这里不再自行探测日志文件，也不读取旧版 ``custom_fields``。
    """
    pipeline = getattr(report, "pipeline", None)
    available = bool(getattr(pipeline, "log_available", False))
    complete = getattr(pipeline, "diagnostics_complete", None)
    # 0.6.5 明确 diagnostics_complete=False 时，即使日志文件存在也不能把
    # 不完整解析当成“零警告”放行；None 是旧报告未知，不据此判失败。
    summary.available = available and complete is not False
    summary.source = "log" if summary.available else "unavailable"
    summary.diagnostics_complete = complete
    summary.parse_failures = list(getattr(pipeline, "parse_failures", []) or [])
    summary.outcome = str(getattr(pipeline, "outcome", "unknown") or "unknown")
    summary.outcome_detail = str(getattr(pipeline, "outcome_detail", "") or "")
    summary.truncated = summary.outcome == "truncated"
    return summary


class ReportWriteError(OSError):
    """无法持久化诊断 JSON。"""


def generate_report_from_latest_log(
    auxdir: str | Path,
    jobname: str,
    root_file: str | None = None,
) -> tuple[Path | None, str | None]:
    """从最近一次编译日志生成 PyTeXLogs 默认 JSON 报告（不触发编译）。

    返回 ``(JSON 路径, 失败原因)``。日志不存在或解析失败时返回原因，
    写盘失败时抛出 ``ReportWriteError``。日志可用性以 0.6.5 的
    ``report.pipeline.log_available`` 为准；缺失日志时删掉库刚写出的空报告，
    避免在项目目录留下误导性的 JSON。

    引用跟踪在这里刻意保持开启：构建路径已跳过 refs（见 ``_run_pipeline``），
    ``-r`` 是引用变更 diff 的唯一消费者，基线由上一次 ``-r``/独立 CLI 留下。
    """
    log_path = Path(auxdir) / f"{jobname}.log"
    try:
        report = _run_pipeline(
            jobname=jobname,
            auxdir=str(auxdir),
            root_file=root_file,
            translate_fn=set_language("diagnostics"),
            write_report=True,
            include_references=True,
        )
    except OSError as exc:
        raise ReportWriteError(f"{type(exc).__name__}: {exc}") from exc
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"

    pipeline = getattr(report, "pipeline", None)
    available = bool(getattr(pipeline, "log_available", False))
    write = getattr(report, "report_write", None)
    path = getattr(write, "path", None)
    if not available:
        if path:
            try:
                Path(path).unlink()
            except OSError:
                pass
        return None, f"未找到可读的编译日志: {log_path}"

    error = getattr(write, "error", None)
    if error:
        raise ReportWriteError(str(error))
    if not path:
        return None, "报告未生成"
    return Path(path), None


def _apply_report_status(summary: LogSummary, report) -> LogSummary:
    """把 0.6.5 报告里的 ``report.report_write`` 抄到 ``LogSummary``。

    写盘结果现在是公开字段 ``ReportWriteResult(path=..., error=...)``，
    不再读取 ``custom_fields`` 私有键；调用方据此决定是否向用户宣称
    "报告已生成"。
    """
    write = getattr(report, "report_write", None)
    summary.report_path = getattr(write, "path", None) or None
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
) -> LogSummary:
    """分析编译成功日志，只返回计数、issues 与条目，不生成终端文本。"""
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
        )
    except Exception:
        logger.debug("成功摘要生成失败", exc_info=True)
        return LogSummary(
            available=False,
            source="unavailable",
            jobname=jobname,
            root_file=root_file,
            log_path=str(log_path),
            diagnostics_complete=False,
        )

    rows = _iter_entries(report)
    errors = [row for row in rows if _level_name(row[1]) == "error"]
    warnings = [row for row in rows if _level_name(row[1]) == "warning"]
    typesetting = [row for row in rows if _level_name(row[1]) == "typesetting"]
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
    counts.issues = [
        _entry_issue(
            entry,
            jobname=jobname,
            root_file=root_file,
            tool_name=_tool_name(tool),
        )
        for _rank, entry, tool in (errors + warnings)[:MAX_JSON_ISSUES]
    ]
    counts.warning_entries = warnings
    counts.typesetting_entries = typesetting
    _apply_report_status(counts, report)
    return counts
