"""PyTeXMK 诊断报告导出：把 PyTeXLogs 生成的 JSON 报告转成 Markdown。

设计约束：

* Markdown 报告**只以 JSON 报告为输入**，不在内存里另起一套解析；
* 不写 Rich 标记，保证 ``.md`` 可直接在编辑器 / GitHub / issue 中阅读；
* 写失败不抛未捕获异常：保留已成功的 JSON，返回结构化失败，由 CLI 打印
  警告并决定退出码 ``9``。
"""

from dataclasses import dataclass, field
from pathlib import Path

from pytexmk.base.i18n import hint_language, set_language
from pytexmk.io.file_ops import atomic_write_text

_ = set_language("report_md")


@dataclass(slots=True)
class ReportExportResult:
    """一次 Markdown 报告导出的可核对结果。"""

    json_path: Path | None = None
    md_path: Path | None = None
    #: 导出过程中缺失的必需文件（JSON 不存在时记录）
    missing: list[str] = field(default_factory=list)
    #: 失败原因；成功时为 ``None``
    error: str | None = None

    @property
    def ok(self) -> bool:
        """JSON 与 Markdown 都已落盘。"""
        return self.error is None and self.md_path is not None and self.json_path is not None


def _load_report(json_path: Path):
    """用 0.6.6 的 ``load_report`` 读取 JSON，保留 rule_id 等结构化字段。"""
    from pytexlogs import load_report

    return load_report(json_path)


def _iter_report_entries(report) -> list[tuple[str, object]]:
    """从报告模型中取出 ``(工具名, LogEntry)``；遍历由库 ``iter_entries`` 提供。"""
    return [
        (str(getattr(tool, "tool_name", "") or ""), entry)
        for tool, entry in report.iter_entries()
    ]


def _level_key(level: str) -> int:
    from pytexlogs import LEVEL_ORDER

    try:
        return LEVEL_ORDER.index(level)
    except ValueError:
        return len(LEVEL_ORDER)


def _md_code(value: object) -> str:
    """行内代码；内容自带反引号时用双反引号包裹。"""
    text = " ".join(str(value or "").split()) or "-"
    if "`" in text:
        return f"`` {text} ``"
    return f"`{text}`"


def _md_cell(value: object) -> str:
    """表格单元格：转义竖线，压缩换行。"""
    text = " ".join(str(value or "").split()) or "-"
    return text.replace("|", "\\|")


def _md_text(value: object) -> str:
    """条目正文：压缩空白，转义会破坏 Markdown 结构的尖括号与 HTML 实体。"""
    text = " ".join(str(value or "").split())
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _md_list(values, *, limit: int = 6) -> str:
    """把列表压成单元格文本；控制长列表，避免构建诊断表失控。"""
    items = [str(value) for value in (values or []) if str(value)]
    if not items:
        return "-"
    shown = items[:limit]
    suffix = f" {_('… 等 %(n)s 项') % {'n': len(items)}}" if len(items) > limit else ""
    return _md_cell(_("；").join(shown) + suffix)


def _pipeline_lines(report) -> list[str]:
    """把 0.6.6 的 ``pipeline`` 元数据渲染成 Markdown 构建诊断表。"""
    pipeline = getattr(report, "pipeline", None)
    if pipeline is None:
        return []
    complete = getattr(pipeline, "diagnostics_complete", None)
    complete_text = _("未知") if complete is None else (_("是") if complete else _("否"))
    tracked = getattr(pipeline, "references_tracked", None)
    tracked_text = _("未知") if tracked is None else (_("是") if tracked else _("否"))
    outcome = str(getattr(pipeline, "outcome", "unknown") or "unknown")
    detail = str(getattr(pipeline, "outcome_detail", "") or "")
    failed_steps = _md_list(getattr(pipeline, "failed_steps", ()))
    parsed = getattr(pipeline, "parse_failures_text", lambda: "")() or "-"
    missing_inputs = _md_list(getattr(pipeline, "fls_missing_inputs", ()))
    missing_outputs = _md_list(getattr(pipeline, "fls_missing_outputs", ()))
    log_file = str(getattr(pipeline, "log_file", "") or "")
    return [
        _("## 构建诊断"),
        "",
        "| " + _("项目") + " | " + _("内容") + " |",
        "| --- | --- |",
        f"| {_('构建结局')} | {_md_code(outcome)} |",
        f"| {_('结局依据')} | {_md_cell(detail)} |",
        f"| {_('失败步骤')} | {failed_steps} |",
        f"| {_('诊断完整')} | {_md_cell(complete_text)} |",
        f"| {_('解析失败')} | {_md_cell(parsed)} |",
        f"| {_('FLS 缺失输入')} | {missing_inputs} |",
        f"| {_('FLS 缺失输出')} | {missing_outputs} |",
        f"| {_('引用跟踪')} | {_md_cell(tracked_text)} |",
        f"| {_('主日志')} | {_md_code(log_file or '-')} |",
        "",
    ]


def _hint_for(entry, *, tool_name: str, jobname: str, root_file: str) -> object | None:
    try:
        from pytexlogs import ConfigError, ParseError, hint_for_entry

        return hint_for_entry(
            entry,
            jobname=jobname,
            root_file=root_file or None,
            language=hint_language(),
            tool_name=tool_name or None,
        )
    except (ConfigError, ParseError, OSError):
        return None


def _entry_block(
    entry,
    *,
    tool_name: str,
    jobname: str,
    root_file: str,
) -> list[str]:
    """一条 ``LogEntry`` → Markdown 小节（位置、正文、可选建议与命令）。"""
    file_name = str(getattr(entry, "file", "") or root_file or jobname)
    line = int(getattr(entry, "line", 0) or 0)
    location = f"{file_name}:{line}" if line else file_name
    text = _md_text(getattr(entry, "text", "") or "")
    lines = [f"**{_md_code(location)}** — {text}", ""]

    hint = _hint_for(entry, tool_name=tool_name, jobname=jobname, root_file=root_file)
    if hint is not None and getattr(hint, "text", None):
        lines.append(f"> **{_('建议')}**：{_md_text(hint.text)}")
        commands = list(getattr(hint, "commands", ()) or ())
        if commands:
            lines.extend([">", "> ```bash"])
            lines.extend(f"> {command}" for command in commands)
            lines.append("> ```")
        lines.append("")
    return lines


def write_markdown_report_from_json(json_path: str | Path, md_path: str | Path) -> Path:
    """读取 PyTeXLogs 的 JSON 报告，生成 Markdown 报告并返回路径。

    JSON 缺失 / 解析失败 / 写盘失败都会抛出异常，由 :func:`export_report`
    统一转成结构化失败。
    """
    json_file = Path(json_path)
    md_file = Path(md_path)
    report = _load_report(json_file)

    from pytexlogs import LEVEL_LABEL

    def _label(level: str) -> str:
        return LEVEL_LABEL.get(level, level)

    jobname = str(getattr(report, "jobname", "") or json_file.stem)
    root_file = str(getattr(report, "root_file", "") or f"{jobname}.tex")
    generated_at = str(getattr(report, "generated_at", "") or "-")
    auxdir = str(getattr(report, "auxdir", "") or "-")
    caller_version = str(getattr(report, "caller_version", "") or "unknown")
    schema_version = getattr(report, "schema_version", None)

    entries = _iter_report_entries(report)
    grouped: dict[str, list[tuple[str, object]]] = {}
    for tool_name, entry in entries:
        level = entry.level.value
        grouped.setdefault(level, []).append((tool_name, entry))

    total = len(entries)
    lines = [
        f"# {_('PyTeXMK 诊断报告')}：{_md_cell(jobname)}",
        "",
        f"> {_('由 `pytexmk -r` 读取最近一次编译日志生成；原始数据保留在 [同名 `.json` 文件](<%(file)s>)。') % {'file': json_file.name}}",
        "",
        "| " + _("项目") + " | " + _("内容") + " |",
        "| --- | --- |",
        f"| {_('主文件')} | {_md_code(root_file)} |",
        f"| jobname | {_md_code(jobname)} |",
        f"| {_('辅助目录')} | {_md_code(auxdir)} |",
        f"| {_('生成时间')} | {_md_code(generated_at)} |",
        f"| PyTeXMK {_('版本')} | {_md_code(caller_version)} |",
        f"| {_('报告 schema')} | {_md_code('-' if schema_version is None else schema_version)} |",
        f"| {_('条目总数')} | {total} |",
        "",
        *_pipeline_lines(report),
        _("## 概览"),
        "",
        "| " + _("等级") + " | " + _("条目数") + " |",
        "| --- | ---: |",
    ]
    for level in sorted(grouped, key=_level_key):
        lines.append(f"| {_label(level)} | {len(grouped[level])} |")
    lines.extend([f"| **{_('合计')}** | **{total}** |", ""])

    if not grouped:
        lines.append(_("日志里没有解析出任何条目。"))
        lines.append("")
    for level in sorted(grouped, key=_level_key):
        label = _label(level)
        lines.extend([_("## %(label)s（%(n)s）") % {"label": label, "n": len(grouped[level])}, ""])
        for tool_name, entry in sorted(
            grouped[level],
            key=lambda item: (
                str(getattr(item[1], "file", "") or ""),
                int(getattr(item[1], "line", 0) or 0),
            ),
        ):
            lines.extend(
                _entry_block(
                    entry,
                    tool_name=tool_name,
                    jobname=jobname,
                    root_file=root_file,
                )
            )

    atomic_write_text(md_file, "\n".join(lines).rstrip() + "\n")
    return md_file


def export_report(json_path: str | Path, md_path: str | Path) -> ReportExportResult:
    """把 JSON 报告导出为 Markdown 报告，返回结构化结果；不吞掉失败原因。"""
    json_file = Path(json_path)
    md_file = Path(md_path)
    result = ReportExportResult(json_path=json_file)

    if not json_file.is_file():
        result.missing.append(str(json_file))
        result.error = f"{_('缺少 JSON 报告')}: {json_file}"
        return result

    try:
        from pytexlogs import ConfigError, ParseError

        result.md_path = write_markdown_report_from_json(json_file, md_file)
    except (ConfigError, ParseError, OSError) as exc:
        result.error = f"{type(exc).__name__}: {exc}"
        result.missing.append(str(md_file))
        return result

    return result
