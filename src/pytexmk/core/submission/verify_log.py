"""投稿包诊断日志、提交清单与验证告警文本。"""

import time
from pathlib import Path

from ...base.i18n import set_language
from .compat import CompatReport
from .model import EmValidation, PackResult

_ = set_language("submission")

def validation_warning_items(validation: EmValidation) -> list[tuple[str, list[str]]]:
    """告警级验证信号：未定义交叉引用 / 文献引用；不阻断候选包发布。

    返回 ``(标签, 名称清单)`` 列表，供面板黄色告警与诊断日志复用同一口径。
    """
    items: list[tuple[str, list[str]]] = []
    if validation.undefined_refs:
        items.append((_("未定义交叉引用"), validation.undefined_refs))
    if validation.undefined_citations:
        items.append((_("未定义文献引用"), validation.undefined_citations))
    return items


def sanitize_manifest_lines(sanitized: list[str]) -> list[str]:
    """导言区净化记录。"""
    return [_("## 导言区净化"), *(f"- {note}" for note in sanitized), ""]


def manifest_checklist() -> list[str]:
    """提交前检查清单（默认打包；``em`` 平铺包另收本轮 ``.bbl``）。"""
    return [
        _("## 提交前检查清单"),
        _("- [ ] 在期刊系统允许的 pdflatex 版本上完整编译一次"),
        _("- [ ] 确认图片路径/文件名大小写与包内一致"),
        _("- [ ] 包内未附 .bbl：期刊端需运行 bibtex/biber 后重新编译参考文献"),
        _("- [ ] 检查版权/基金信息是否随投稿系统要求单独填写"),
        "",
    ]


def _compat_log_lines(compat: CompatReport, sanitize: bool) -> list[str]:
    """日志用的兼容性明细：宏包原因 + 每个字符的计数与出现位置。

    ``sanitize=True`` 时宏包已被净化注释，标注为“无需手改”，与正文字符分开写。
    """
    if not compat.incompatible_packages and not compat.non_ascii_chars:
        return []
    lines = [_("## pdflatex 兼容性（正文仅报告；导言区按需净化；注释已跳过）"), ""]
    if compat.incompatible_packages:
        state = _("提交副本已注释，无需手改") if sanitize else _("未自动处理，需手改")
        lines.append(
            _("### 不兼容宏包（%(n)s 个，%(state)s）")
            % {"n": len(compat.incompatible_packages), "state": state}
        )
        lines.extend(f"- {package}: {reason}" for package, reason in compat.incompatible_packages.items())
        lines.append("")
    if compat.non_ascii_chars:
        total = sum(compat.non_ascii_chars.values())
        lines.append(
            _("### 非 ASCII 字符（%(n)s 种，共 %(total)s 次）")
            % {"n": len(compat.non_ascii_chars), "total": total}
        )
        for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: (-kv[1], kv[0])):
            spots = compat.char_locations.get(char, [])
            where = f"：{', '.join(spots)}" if spots else ""
            lines.append(f"- {char} (U+{ord(char):04X}) × {count}{where}")
        lines.append("")
        lines.append(
            _(
                "说明：注释（行首/行尾）、verbatim/comment 环境、\\url/\\lstinline 参数里的"
                "字符不参与统计；条件块（\\iffalse）内的内容按正文统计。"
            )
        )
        lines.append("")
        lines.append(_("这些字符在提交副本里保持原样，需手工改成 ASCII 写法或删除；"))
        lines.append(_("中文/日文/俄文等非拉丁正文需要 ctex/xeCJK/babel 等方案，pdflatex 无法处理。"))
        lines.append("")
    return lines


def _diagnostic_header(result: PackResult) -> list[str]:
    try:
        zip_bytes = result.zip_path.stat().st_size
    except OSError:
        zip_bytes = 0
    return [
        _("# PyTeXMK 投稿包诊断日志"),
        f"{_('# 生成时间')}: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"{_('# 包文件')}: {result.zip_path}",
        f"{_('# 包内文件')}: {len(result.files)}",
        f"{_('# 体积')}: {zip_bytes} {_('字节')}（{zip_bytes / 1024 / 1024:.2f} MB）",
        f"{_('# PDF 页数')}: {result.pdf_pages if result.pdf_pages is not None else _('未知')}",
        f"{_('# 编译轮数')}: {result.rounds if result.rounds is not None else _('未知')}",
        f"# SHA-256: {result.sha256}",
        "",
        _("## 结论"),
    ]


def _diagnostic_conclusion(result: PackResult) -> list[str]:
    lines: list[str] = []
    if result.compat.ok:
        lines.append(_("- 未发现 pdflatex 处理不了的非 ASCII 字符或不兼容宏包。"))
    else:
        if result.compat.incompatible_packages:
            count = len(result.compat.incompatible_packages)
            if result.sanitize:
                lines.append(
                    _("- 不兼容宏包 %(n)s 个，已在提交副本中注释，无需手工处理。")
                    % {"n": count}
                )
            else:
                lines.append(
                    _("- 不兼容宏包 %(n)s 个，仍留在提交副本里（keep_preamble 保留了导言区），需手工处理。")
                    % {"n": count}
                )
        if result.compat.non_ascii_chars:
            lines.append(
                _("- 非 ASCII 字符 %(n)s 种，共 %(total)s 次，提交副本未做转换。")
                % {
                    "n": len(result.compat.non_ascii_chars),
                    "total": sum(result.compat.non_ascii_chars.values()),
                }
            )
            lines.append(_("- 若期刊只接受 pdflatex：把这些字符改成 ASCII 写法或删除，再重新打包。"))
    return lines


def _diagnostic_artifacts(result: PackResult) -> list[str]:
    where = result.fls_path.as_posix() if result.fls_path is not None else ".fls"
    lines = [_("- 依赖清单来自 %(where)s。") % {"where": where}]
    if result.pdf_bytes is None:
        lines.append(_("- 未找到构建 PDF，页数未知，无法判断源码与 PDF 是否同版。"))
    elif result.stale_sources:
        names = _("、").join(result.stale_sources[:3])
        more = _(" 等 %(n)s 个") % {"n": len(result.stale_sources)} if len(result.stale_sources) > 3 else ""
        lines.append(
            _("- PDF 早于 %(names)s%(more)s：建议重新编译后再提交。")
            % {"names": names, "more": more}
        )
    else:
        lines.append(_("- PDF 不旧于任何入包源文件。"))
    return lines


def _diagnostic_validation(validation: EmValidation) -> list[str]:
    lines: list[str] = []
    if validation.ok:
        lines.append(_("- 候选 ZIP 本机编译验证通过。"))
        if validation.engine:
            lines.append(
                f"{_('- 引擎')}: {validation.engine} {validation.engine_version}"
                f"（{validation.distribution}）"
            )
        if validation.pdf_pages is not None:
            lines.append(f"{_('- 验证 PDF 页数')}: {validation.pdf_pages}")
        if validation.rounds is not None:
            lines.append(f"{_('- 验证轮数')}: {validation.rounds}")
        for label, names in validation_warning_items(validation):
            lines.append(f"- {label}: {', '.join(names)}")
        return lines
    lines.append(_("- 候选 ZIP 本机编译验证未通过；已保留上次成功的 ZIP。"))
    if validation.error:
        lines.append(f"{_('- 错误')}: {validation.error}")
    if validation.undefined_refs:
        lines.append(f"{_('- 未定义交叉引用')}: {', '.join(validation.undefined_refs)}")
    if validation.undefined_citations:
        lines.append(f"{_('- 未定义文献引用')}: {', '.join(validation.undefined_citations)}")
    if validation.missing_files:
        lines.append(f"{_('- 缺失文件')}: {', '.join(validation.missing_files)}")
    return lines


def diagnostic_log_text(result: PackResult) -> str:
    """汇总投稿包的全部诊断信息；终端只提示日志位置。"""
    lines = _diagnostic_header(result)
    lines.extend(_diagnostic_conclusion(result))
    lines.extend(["", _("## 产物检查")])
    lines.extend(_diagnostic_artifacts(result))

    validation = getattr(result, "em_validation", None)
    if validation is not None:
        lines.extend(["", _("## 解包验证")])
        lines.extend(_diagnostic_validation(validation))

    lines.extend(["", _("## 包内文件"), *(f"- {name}" for name in result.files), ""])
    if result.sanitized:
        lines.extend(sanitize_manifest_lines(result.sanitized))
    lines.extend(_compat_log_lines(result.compat, result.sanitize))
    lines.extend(manifest_checklist())
    return "\n".join(lines) + "\n"


def write_diagnostic_log(result: PackResult, path: Path) -> Path:
    """把诊断日志写到 ``<包名>.log``（与 zip 同目录，不进包）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(diagnostic_log_text(result), encoding="utf-8")
    return path


def _em_success_lines(result: PackResult, validation: EmValidation) -> list[str]:
    lines = [_("- 候选 ZIP 本机编译验证通过。")]
    if validation.engine:
        lines.append(
            f"{_('- 引擎')}: {validation.engine} {validation.engine_version}"
            f"（{validation.distribution}）"
        )
    if validation.pdf_pages is not None:
        lines.append(f"{_('- 验证 PDF 页数')}: {validation.pdf_pages}")
    if result.notes_path is not None:
        lines.append(f"{_('- 上传指南')}: {result.notes_path}")
    for label, names in validation_warning_items(validation):
        lines.append(f"- {label}: {', '.join(names)}")
    return lines


def _em_failure_lines(result: PackResult, validation: EmValidation) -> list[str]:
    lines = [_("- 候选 ZIP 本机编译验证未通过；已保留上次成功的 ZIP。")]
    if result.notes_path is not None:
        lines.append(f"{_('- 上次成功包指南')}: {result.notes_path}")
    if validation.error:
        lines.append(f"{_('- 错误')}: {validation.error}")
    if validation.undefined_refs:
        lines.append(f"{_('- 未定义交叉引用')}: {', '.join(validation.undefined_refs)}")
    if validation.undefined_citations:
        lines.append(f"{_('- 未定义文献引用')}: {', '.join(validation.undefined_citations)}")
    if validation.missing_files:
        lines.append(f"{_('- 缺失文件')}: {', '.join(validation.missing_files)}")
    return lines


def _em_validation_lines(
    result: PackResult,
    validation: EmValidation | None,
    backends: list[str],
) -> list[str]:
    lines = [_("## 验证结论")]
    if validation is None:
        lines.append(_("- 未执行编译验证。"))
    elif validation.ok:
        lines.extend(_em_success_lines(result, validation))
    else:
        lines.extend(_em_failure_lines(result, validation))
    if backends:
        lines.append(f"{_('- 检测到的后端')}: {', '.join(backends)}")
    return lines


def em_diagnostic_text(
    result: PackResult,
    *,
    backends: list[str],
    validation: EmValidation | None,
) -> str:
    lines = [
        _("# PyTeXMK EM 投稿包诊断日志"),
        f"{_('# 生成时间')}: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"{_('# 包文件')}: {result.zip_path}",
        f"{_('# 包内文件')}: {len(result.files)}",
        f"# SHA-256: {result.sha256}",
        "",
    ]
    lines.extend(_em_validation_lines(result, validation, backends))

    if result.warnings:
        lines.extend(["", _("## 告警")])
        lines.extend(f"- {warning}" for warning in result.warnings)

    lines.extend(["", _("## 包内文件（按指南顺序）")])
    lines.extend(f"- {entry['order']}. [{entry['type']}] {entry['file']} — {entry['purpose']}" for entry in result.em_entries)
    return "\n".join(lines) + "\n"
