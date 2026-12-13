"""PyTeXMK CLI 投稿包展示层：``-sp`` 的面板、告警与产物摘要。"""

from pathlib import Path

from rich.text import Text

from ..base.console import console
from ..base.exit import EXIT_ERROR, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import (
    category_header as _category_header,
)
from ..base.messages import (
    panel_kv as _panel_kv,
)
from ..base.messages import (
    panel_rule as _panel_rule,
)
from ..base.messages import (
    phase_header,
    print_message,
)
from .diagnostics_view import render_diagnostics_notice, render_warning_block
from .display_paths import display_relative
from .pack_issues import print_pack_issues
from .pack_state import SubmissionContext
from .state import WorkflowState

_ = set_language("cli_workflow")


def _link_label(path: Path, root: Path) -> Text:
    """可点击路径标签：相对路径显示，链接指向绝对 ``file://`` URI（VSCode 可跳转）。"""
    rel = display_relative(path, root)
    try:
        uri = path.resolve().as_uri()
        return Text.from_markup(f"[dim][link={uri}]{rel}[/link][/dim]")
    except (OSError, ValueError):
        return Text(rel, style="dim")


def print_submission_header(state: WorkflowState, pack_only: bool) -> None:
    print_message(_("开始投稿包处理"), "additional")
    em = state.submission.submission_preset == "em"
    _panel_kv(_("处理类型"), _("EM 投稿包") if em else _("普通投稿包"))
    if pack_only:
        if state.project.project_name:
            _panel_kv(_("主文件名"), f"{state.project.project_name}.tex")
        if state.project.compiled_program:
            _panel_kv(_("编译程序"), state.project.compiled_program)


def _print_pack_warnings(warnings: list[str]) -> None:
    if warnings:
        extra = "" if len(warnings) == 1 else _(" 等 %(n)s 项") % {"n": len(warnings)}
        _panel_kv(_("打包告警"), warnings[0] + extra, value_style="yellow")


def _panel_validation_warnings(validation) -> None:
    """未定义引用 / 文献：成功与失败面板共用同一组 KV 行与顺序。"""
    if validation.undefined_refs:
        _panel_kv(_("未定义引用"), ", ".join(validation.undefined_refs), value_style="yellow")
    if validation.undefined_citations:
        _panel_kv(_("未定义文献"), ", ".join(validation.undefined_citations), value_style="yellow")


def _print_validation_summary(validation, *, verbose: bool) -> None:
    console.print()
    phase_header(_("编译结束"))
    engine = validation.engine or "?"
    detail = _("通过 · %(engine)s") % {"engine": engine}
    if validation.pdf_pages is not None:
        detail = _("通过 · %(engine)s · %(pages)s 页") % {
            "engine": engine,
            "pages": validation.pdf_pages,
        }
    _panel_kv(_("验证复编"), detail, value_style="green")
    if validation.rounds is not None:
        _panel_kv(_("复编轮数"), _("%(n)s 轮") % {"n": validation.rounds}, value_style="dim")
    if verbose and validation.engine_version and validation.engine_version != "?":
        version = validation.engine_version
        if validation.distribution and validation.distribution != "?":
            version += f"（{validation.distribution}）"
        _panel_kv(_("引擎版本"), version, value_style="dim")

    # notice 只按报告算一次：面板“诊断状态”行与文本详情块共用同一份结果，
    # 避免同一份报告链接在 verbose 模式下被解析两遍。
    notice = (
        render_diagnostics_notice(validation.warning_summary)
        if validation.warning_summary is not None
        else []
    )
    if validation.summary_available:
        warnings = validation.summary_warnings + validation.summary_typesetting
        errors = validation.summary_errors
        _panel_kv(_("警告问题"), _("%(n)s 个") % {"n": warnings}, value_style="yellow" if warnings else "")
        _panel_kv(_("报错问题"), _("%(n)s 个") % {"n": errors}, value_style="red" if errors else "")
    else:
        _panel_kv(
            _("诊断状态"),
            notice[0] if notice else _("诊断不完整，警告计数不可用"),
            value_style="yellow",
        )
    _panel_validation_warnings(validation)
    if verbose and validation.warning_summary is not None:
        block = render_warning_block(validation.warning_summary, notice=notice)
        if block:
            console.print()
            for line in block.splitlines():
                console.print(Text(line))


def render_missing_fls(ctx: SubmissionContext, exc) -> None:
    """缺 ``.fls`` 硬前置：不兜底出包，保留旧包并以错误退出。"""
    state = ctx.state
    print_message(_("无法生成投稿包"), "error")

    _category_header(_("失败"))
    _panel_kv(_("主文件"), display_relative(exc.main_file, ctx.root))
    _panel_kv(_("预期清单"), display_relative(exc.fls_path, ctx.root))
    _panel_kv(_("原因"), str(exc), value_style="red")
    _panel_kv(
        _("可执行命令"),
        f"pytexmk -f {state.project.project_name}.tex",
        value_style="dim",
    )

    old_pack = (ctx.root / ctx.submit_dir) / f"{state.project.project_name}-submission.zip"
    if state.submission.submission_preset == "em":
        old_pack = old_pack.with_name(f"{state.project.project_name}-em-submission.zip")
    if old_pack.exists():
        _panel_kv(_("旧包状态"), _("保留未改动: ") + display_relative(old_pack, ctx.root))
    else:
        _panel_kv(_("旧包状态"), _("目录下没有可保留的成功 ZIP"), value_style="yellow")
    console.print()
    _panel_rule("=", style="white")
    exit_pytexmk(EXIT_ERROR)


def render_submission_panel(ctx: SubmissionContext, result) -> None:
    """验证失败走失败面板；成功走包产物 / 日志 / 一致性摘要。"""
    validation = result.em_validation
    if validation is not None and not result.em_ok:
        _render_validation_failure(ctx, result)
        return
    _render_success_panel(ctx, result)


def _render_validation_failure(ctx: SubmissionContext, result) -> None:
    validation = result.em_validation

    # 验证失败：先打印本次诊断与旧包状态，再以非零退出；不对尚未发布的
    # 最终 ZIP 调 .stat()，也不在此时宣称“投稿包已生成”。
    print_message(_("验证复编未通过"), "error")

    _category_header(_("失败"))
    if result.log_path is not None:
        _panel_kv(_("诊断日志"), _link_label(result.log_path, ctx.root))

    if validation.error:
        _panel_kv(_("错误"), validation.error, value_style="red")
    if validation.missing_files:
        _panel_kv(_("缺失文件"), ", ".join(validation.missing_files), value_style="red")
    _panel_validation_warnings(validation)
    _print_pack_warnings(result.warnings)

    previous = result.zip_path
    if previous is not None and previous.exists():
        _panel_kv(_("保留的旧包"), display_relative(previous, ctx.root))
    else:
        _panel_kv(_("旧包状态"), _("本次未发布新包；目录下没有可保留的成功 ZIP"), value_style="yellow")
    if result.notes_path is not None:
        _panel_kv(_("保留的旧指南"), display_relative(result.notes_path, ctx.root))
    console.print()
    _panel_rule("=", style="white")
    exit_pytexmk(EXIT_ERROR)


def _print_pdf_product(ctx: SubmissionContext, result, *, em_preset: bool) -> None:
    """打印 PDF 产物状态：EM 源码包、缺 PDF、源码更新或一致。"""
    state = ctx.state
    if em_preset:
        _panel_kv(_("PDF 产物"), _("源码包不附编译 PDF"), value_style="dim")
    elif result.pdf_bytes is None:
        pdf_rel = display_relative(
            Path(state.project.outdir)
            / f"{state.project.output_name or state.project.project_name}.pdf",
            ctx.root,
        )
        _panel_kv(
            _("PDF 产物"),
            _("未找到 %(p)s，包内不带 PDF；建议先编译再打包") % {"p": pdf_rel},
            value_style="yellow",
        )
    elif result.stale_sources:
        _panel_kv(
            _("PDF 一致性"),
            _("PDF 早于 %(n)s 个包内文件（如 %(f)s），建议重编译后再重新打包。")
            % {"n": len(result.stale_sources), "f": result.stale_sources[0]},
            value_style="yellow",
        )
    else:
        _panel_kv(
            _("产物检查"),
            _("通过：.fls 齐全，PDF 不旧于入包源码"),
            value_style="green",
        )


def _print_preamble(ctx: SubmissionContext, result) -> None:
    """打印导言区自动处理摘要；无内容时不出行。"""
    preamble = []
    if result.sanitized:
        preamble.append(_("%(n)s 项（已自动处理）") % {"n": len(result.sanitized)})
    if ctx.sanitize and result.compat.incompatible_packages:
        names = list(result.compat.incompatible_packages)
        shown = _("、").join(names if ctx.verbose else names[:3])
        if not ctx.verbose and len(names) > 3:
            shown += _("等")
        preamble.append(_("%(shown)s（已在提交副本中注释，无需手改）") % {"shown": shown})
    if preamble:
        _panel_kv(_("导言区"), " · ".join(preamble), value_style="yellow")


def _render_success_panel(ctx: SubmissionContext, result) -> None:
    from ..core.submission import count_submission_files, validation_warning_items

    validation = result.em_validation
    size_mb = result.zip_path.stat().st_size / 1024 / 1024

    preset = ctx.state.submission.submission_preset
    em_preset = preset == "em"

    if validation is not None:
        _print_validation_summary(validation, verbose=ctx.verbose)

    # ── 绿横幅 · 完成：包产物 / 日志 / 产物检查 ──
    banner = _("EM 投稿包已生成") if em_preset else _("投稿包已生成")
    # 成功/完毕横幅用 ▓ 底纹（同“完成所有编译”），绿色粗分隔线。
    print_message(banner, "success")

    _panel_kv(_("包路径"), display_relative(result.zip_path, ctx.root))

    # 体积/文件数/页数合成一行“包信息”，不再各占一行；轮次归到验证复编段。
    parts = [_("%(n)s 个文件") % {"n": count_submission_files(result.files)}]
    if not em_preset and result.pdf_pages is not None:
        parts.append(_("PDF %(n)s 页") % {"n": result.pdf_pages})
    _panel_kv(
        _("包信息"),
        _("体积 %(size)s MB (%(detail)s)")
        % {"size": f"{size_mb:.2f}", "detail": _("，").join(parts)},
    )

    if getattr(result, "notes_path", None) is not None:
        _panel_kv(
            _("上传指南"),
            display_relative(result.notes_path, ctx.root),
            value_style="dim",
        )
    if result.sha256:
        digest = result.sha256 if ctx.verbose else result.sha256[:16] + _("…（完整值见日志）")
        _panel_kv("SHA-256", digest, value_style="dim")
    warnings = result.warnings
    if validation is not None:
        validation_warnings = {
            f"{label}: {', '.join(names)}"
            for label, names in validation_warning_items(validation)
        }
        warnings = [warning for warning in warnings if warning not in validation_warnings]
    _print_pack_warnings(warnings)
    if result.log_path is not None:
        _panel_kv(_("诊断日志"), _link_label(result.log_path, ctx.root))

    _print_pdf_product(ctx, result, em_preset=em_preset)
    _print_preamble(ctx, result)

    _panel_kv(_("打包耗时"), f"{ctx.elapsed:.2f} s", value_style="dim")
    print_pack_issues(result.compat, sanitize=ctx.sanitize, verbose=ctx.verbose)

    console.print()
    _panel_rule("=", style="white")
