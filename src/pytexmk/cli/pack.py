"""PyTeXMK CLI 投稿包编排与面板：-sp 的预检、打包与验证摘要。"""

import time
from dataclasses import dataclass
from pathlib import Path

from rich.text import Text

from ..base.console import console, get_text_len, presenter, total_len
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
    suppressed_output,
)
from ..base.messages import (
    wrap_display as _wrap_display,
)
from .diagnostics_view import render_warning_block
from .display_paths import display_relative
from .panel import print_compile_round
from .state import WorkflowState

_ = set_language("cli_workflow")

def is_pack_only(args) -> bool:
    """``-sp`` 单独使用时只打包，不进预处理/预检/编译/警告汇总。

    与 ``-f`` 或任一清理开关同时给出时仍先走完整编译：前者明确要求重编，
    后者清完辅助文件后直接打包只会得到一份缺 ``.fls`` 的兜底包。
    """
    if not getattr(args, "submission_pack", False):
        return False
    if getattr(args, "force_rebuild", False):
        return False
    return not (
        getattr(args, "clean", False)
        or getattr(args, "clean_out", False)
        or getattr(args, "clean_recursive", False)
        or getattr(args, "clean_recursive_out", False)
    )


def _link_label(path: Path, root: Path) -> Text:
    """可点击路径标签：相对路径显示，链接指向绝对 ``file://`` URI（VSCode 可跳转）。"""
    rel = display_relative(path, root)
    try:
        uri = path.resolve().as_uri()
        return Text.from_markup(f"[dim][link={uri}]{rel}[/link][/dim]")
    except (OSError, ValueError):
        return Text(rel, style="dim")


def _char_file_count(compat) -> int:
    """出现非 ASCII 字符的文件数（按 ``文件:行号`` 的冒号前一段去重）。"""
    files = {
        spot.rsplit(":", 1)[0]
        for spots in compat.char_locations.values()
        for spot in spots
        if spot
    }
    return len(files)


def _pack_issue_lines(compat, *, sanitize: bool, verbose: bool = False) -> list[str]:
    """把兼容性问题压成“一处一行”，供终端只显示最前面的几条。

    同一个 ``文件:行号`` 上的多个字符合并成一行（``文件:行号  字 字（N 种）``），
    只有重复出现才写 ``×N``；``verbose`` 改为逐字符一行并列出全部位置。
    ``sanitize=True`` 时不兼容宏包已被导言区净化注释，不算待办，不再进入错误清单。
    """
    issues: list[str] = []
    if not sanitize:
        for package, reason in compat.incompatible_packages.items():
            width = max(20, total_len - 6 - get_text_len(package) - 2)
            rows = _wrap_display(reason, width)
            text = f"{package}: {rows[0]}"
            issues.append(text + "…" if len(rows) > 1 else text)
    if verbose:
        for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: (-kv[1], kv[0])):
            spots = compat.char_locations.get(char) or [""]
            suffix = f" ×{count}" if count > 1 else ""
            issues.append(f"{', '.join(spots)}  {char} (U+{ord(char):04X}){suffix}")
        return issues

    groups: dict[str, list[str]] = {}
    for char, count in sorted(compat.non_ascii_chars.items(), key=lambda kv: (-kv[1], kv[0])):
        spots = compat.char_locations.get(char) or []
        # 没有位置信息时不能拿空字符串当 key 合并，否则所有字符会挤成一行。
        key = spots[0] if spots else f"~{char}"
        groups.setdefault(key, []).append(f"{char}×{count}" if count > 1 else char)
    for key, tokens in groups.items():
        if key.startswith("~"):
            issues.append(" ".join(tokens))
        elif len(tokens) > 1:
            issues.append(
                f"{key}  {' '.join(tokens)}" + _("（%(n)s 种）") % {"n": len(tokens)}
            )
        else:
            issues.append(f"{key}  {tokens[0]}")
    return issues


def print_submission_header(args, state: WorkflowState) -> None:
    print_message(_("开始投稿包处理"), "additional")
    em = state.submission.submission_preset == "em"
    _panel_kv(_("处理类型"), _("EM 投稿包") if em else _("普通投稿包"))
    if is_pack_only(args):
        if state.project.project_name:
            _panel_kv(_("主文件名"), f"{state.project.project_name}.tex")
        if state.project.compiled_program:
            _panel_kv(_("编译程序"), state.project.compiled_program)


def _print_pack_issues(compat, *, sanitize: bool, verbose: bool) -> None:
    issues = _pack_issue_lines(compat, sanitize=sanitize, verbose=verbose)
    pkg_pending = 0 if sanitize else len(compat.incompatible_packages)

    # 问题块：分类头给出“字符数/文件数”，条目只列前 5 项（-vb 时全列），
    # 其余指向诊断日志；块内提示已并入标题。
    if issues:
        console.print()
        chars = len(compat.non_ascii_chars)
        counts = [f"{chars}c", f"{_char_file_count(compat)}f"]
        if pkg_pending:
            counts.append(f"{pkg_pending}p")
        counts = [item for item in counts if item[:-1] != "0"]
        _category_header(_("扫描解析"), "/".join(counts))
        if verbose:
            console.print(
                Text("  " + _("计数：c 字符 / f 文件 / p 宏包"), style="dim")
            )
        if not verbose and len(issues) <= 5:
            console.print(
                Text(
                    "  " + _("pdflatex 无法处理以下内容（逐字位置与全部计数见诊断日志）"),
                    style="bold red",
                )
            )
        limit = len(issues) if verbose else 5
        for issue in issues[:limit]:
            for line in _wrap_display(issue, total_len - 4):
                console.print(Text("    " + line, style="red"))
        if len(issues) > limit:
            console.print(
                Text("    " + _("其余 %(n)s 项见诊断日志") % {"n": len(issues) - limit}, style="dim")
            )


def _print_pack_warnings(warnings: list[str]) -> None:
    if warnings:
        extra = "" if len(warnings) == 1 else _(" 等 %(n)s 项") % {"n": len(warnings)}
        _panel_kv(_("打包告警"), warnings[0] + extra, value_style="yellow")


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

    if validation.summary_available:
        warnings = validation.summary_warnings + validation.summary_typesetting
        errors = validation.summary_errors
        _panel_kv(_("警告问题"), _("%(n)s 个") % {"n": warnings}, value_style="yellow" if warnings else "")
        _panel_kv(_("报错问题"), _("%(n)s 个") % {"n": errors}, value_style="red" if errors else "")
    if validation.undefined_refs:
        _panel_kv(_("未定义引用"), ", ".join(validation.undefined_refs), value_style="yellow")
    if validation.undefined_citations:
        _panel_kv(_("未定义文献"), ", ".join(validation.undefined_citations), value_style="yellow")
    if verbose and validation.warning_summary is not None:
        block = render_warning_block(validation.warning_summary)
        if block:
            console.print()
            for line in block.splitlines():
                console.print(Text(line))


@dataclass
class _SubmissionContext:
    """一次 ``-sp`` 调用的稳定上下文，避免各阶段重复解包状态。"""

    args: object
    state: WorkflowState
    root: Path
    submit_dir: str
    sanitize: bool
    verbose: bool
    quiet: bool
    started: float
    elapsed: float = 0.0


def prepare_submission(args, state: WorkflowState) -> _SubmissionContext:
    """收集打包参数与输出开关；不触发任何编译或文件写入。"""
    verbose = bool(getattr(args, "verbose", False))
    return _SubmissionContext(
        args=args,
        state=state,
        root=Path().resolve(),
        submit_dir=state.submission.submission_output_dir,
        sanitize=not state.submission.submission_keep_preamble,
        verbose=verbose,
        quiet=not verbose,
        started=time.perf_counter(),
    )


def run_submission_validation(ctx: _SubmissionContext):
    """调用核心打包入口；缺 ``.fls`` 时打印硬前置失败面板并退出。"""
    from ..core.submission import MissingFlsError, build_pack

    state = ctx.state

    def on_validation_start() -> None:
        print_message(_("开始验证复编"), "running", output=presenter)

    try:
        with suppressed_output(ctx.quiet):
            result = build_pack(
                Path(),
                state.project.project_name,
                state.project.outdir,
                state.project.auxdir,
                pdf_name=state.project.output_name,
                submit_dir=ctx.submit_dir,
                # 开关全部来自配置文件 [submission]；命令行不再暴露 include-bib / pack-verify。
                sanitize=ctx.sanitize,
                reproducible=state.submission.submission_reproducible,
                preset=state.submission.submission_preset,
                engine=state.project.compiled_program,
                shell_escape=state.build.shell_escape,
                interaction=state.build.interaction or None,
                extra_args=getattr(ctx.args, "extra_args", None),
                max_extra=state.build.max_extra_compilations,
                index=state.project.index_options,
                on_validation_start=on_validation_start,
                on_validation_round=print_compile_round,
            )
    except MissingFlsError as exc:
        # 缺 .fls 硬前置：不兜底出包，点名主文件 / 预期清单 / 建议命令，旧包保留不动。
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

    ctx.elapsed = time.perf_counter() - ctx.started
    return result


def render_submission_panel(ctx: _SubmissionContext, result) -> None:
    """验证失败走失败面板；成功走包产物 / 日志 / 一致性摘要。"""
    validation = result.em_validation
    if validation is not None and not result.em_ok:
        _render_validation_failure(ctx, result)
        return
    _render_success_panel(ctx, result)


def _render_validation_failure(ctx: _SubmissionContext, result) -> None:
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
    if validation.undefined_refs:
        _panel_kv(_("未定义引用"), ", ".join(validation.undefined_refs), value_style="yellow")
    if validation.undefined_citations:
        _panel_kv(_("未定义文献"), ", ".join(validation.undefined_citations), value_style="yellow")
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


def _print_pdf_product(ctx: _SubmissionContext, result, *, em_preset: bool) -> None:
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


def _print_preamble(ctx: _SubmissionContext, result) -> None:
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


def _render_success_panel(ctx: _SubmissionContext, result) -> None:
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
    _print_pack_issues(result.compat, sanitize=ctx.sanitize, verbose=ctx.verbose)

    console.print()
    _panel_rule("=", style="white")


def run_submission_pack(args, state: WorkflowState) -> None:
    """生成投稿 zip，打印摘要；正文不做自动转换，问题在面板下方逐条报出。"""
    ctx = prepare_submission(args, state)
    result = run_submission_validation(ctx)
    render_submission_panel(ctx, result)
