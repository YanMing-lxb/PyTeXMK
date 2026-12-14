"""PyTeXMK CLI 编译编排：构建计划、预检、执行、收尾与构建覆盖。"""

from pathlib import Path

from ..base.console import console, presenter
from ..base.exit import EXIT_COMPILE_FAILED, EXIT_ERROR, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import (
    print_message,
    suppressed_output,
)
from ..base.timing import time_count
from ..core import delivery
from ..core import engine as build_engine
from ..core.delivery.integrity import repair_auxiliary_files
from ..core.project.preflight import check_project, format_report
from ..core.shared.plan import DEFAULT_INDEX_OPTIONS, BuildPlan
from .diagnostics_view import (
    render_warning_block,
    report_failure,
    report_summary,
)
from .pack import is_pack_only, run_submission_pack
from .pack_view import print_submission_header
from .panel import CuratedPanel, is_curated
from .pdf_view import repair as repair_pdfs
from .state import WorkflowState
from .timing_view import time_print

_ = set_language("cli_workflow")

def run(args, state: WorkflowState, *, output=None) -> None:
    """常规编译路径：修复 PDF / 只打包 / 完整编译（清理在 workflow 中单独分派）。"""
    if args.pdf_repair not in (None, False):
        repair = time_count(
            repair_pdfs,
            state.tools.pfo,
            state.project.output_name,
            ".",
            state.project.outdir,
            state.project.auxdir,
            list(args.pdf_repair) or None,
            output=output,
        )
        state.stats.runtime_dict["repair_pdf"] = repair.seconds
        if not repair.value.ok:
            exit_pytexmk(EXIT_ERROR)
        return
    if getattr(args, "submission_pack", False):
        print_submission_header(state, is_pack_only(args))
    if is_pack_only(args):
        run_submission_pack(args, state)
        return
    # 投稿包流程（含 -f -sp）的编译流水账默认收拢进打包面板；-vb 恢复完整回显。
    quiet = getattr(args, "submission_pack", False) and not bool(
        getattr(args, "verbose", False)
    )
    with suppressed_output(quiet):
        compiled = _compile(args, state, output=output)
    if compiled and getattr(args, "submission_pack", False):
        run_submission_pack(args, state)


def finalize(state: WorkflowState) -> None:
    """全部流程收尾：编译后 PDF 预览与耗时统计。"""
    if state.stats.preview_after_compile and state.project.output_name:
        state.tools.pfo.pdf_preview(state.project.output_name, state.project.outdir)
        # 不再在这里 exit：耗时统计与成功摘要还没打印（U3）

    # 批次子项目 / 投稿包编译段不出整张时长统计表：用时由面板逐轮回填记录。
    if state.stats.runtime_dict and not is_curated(state.context.args):
        time_print(
            state.stats.start_time,
            state.stats.runtime_dict,
            program=state.project.compiled_program,
            start_perf=state.stats.start_perf,
        )


def _build_plan(state: WorkflowState, args) -> BuildPlan:
    """把当前状态固化为一次构建的输入。

    "能否复用"与"真正编译"必须看同一份计划，否则判定与执行会因为两套
    字段拼装而漂移。
    """
    curated_child = bool(
        getattr(args, "_batch_child", False)
        or getattr(args, "submission_pack", False)
    )
    return BuildPlan(
        project_name=state.project.project_name,
        engine=state.project.compiled_program,
        out_files=tuple(state.project.out_files),
        aux_files=tuple(state.project.aux_files),
        outdir=state.project.outdir,
        auxdir=state.project.auxdir,
        non_quiet=state.project.non_quiet,
        draft=bool(args.draft),
        force_rebuild=bool(getattr(args, "force_rebuild", False)),
        shell_escape=state.build.shell_escape,
        synctex=state.build.synctex,
        native=state.build.native_build,
        extra_args=tuple(state.build.extra_args or ()),
        interaction=state.build.interaction or None,
        jobname=state.project.output_name,
        max_extra=state.build.max_extra_compilations,
        quiet=curated_child,
        index=getattr(state.project, "index_options", DEFAULT_INDEX_OPTIONS),
    )


def _compile(args, state: WorkflowState, *, output=None) -> bool:
    """执行一次完整编译：原生目录构建 → 编译 → 归档结果 → 诊断摘要。

    返回 True 表示当前 ``outdir`` 里有一对可用的 PDF/SyncTeX（无论是本次新编出来的，
    还是因为“源文件未变”复用的上次产物）。预检阻断会在本函数内直接以非零码退出，
    不再返回一个被调用方忽略的 False。
    """
    _apply_build_overrides(args, state)
    # 命名索引的产物主干不是 jobname；先补齐清单，计划、搬运与清理才认得它们。
    _collect_named_index_aux(state)
    plan = _build_plan(state, args)
    batch_child = bool(getattr(args, "_batch_child", False))
    panel: CuratedPanel | None = None
    if is_curated(args):
        panel = CuratedPanel(state, Path.cwd())
        state.stats.round_callback = panel.round
        if getattr(args, "submission_pack", False):
            print_message(_("开始强制编译"), "running", output=presenter)
        panel.preprocess()
        panel.compile_header()
    elif not batch_child:
        print_message(_("开始预处理"), "additional")

    if state.build.preflight_enabled:
        preflight_report = _run_preflight(state)
        if preflight_report is not None:
            # 预检阻断不是“可以继续的提示”：必须让调用方看到非零退出码。
            exit_pytexmk(EXIT_COMPILE_FAILED)

    if delivery.can_skip(plan).skip:
        if panel is None:
            _report_skipped_compile(state)
        else:
            presenter.print("  " + _("源文件未变，复用上次编译产物"), style="dim")
        # 跳过编译不等于跳过诊断：日志分析照常执行，终端仍显示警告 / 错误。
        _finish_compile(state, plan, status="skipped")
        if panel is not None:
            panel.postprocess()
        return True

    _prepare_project_state(state, plan, output=output)
    before = delivery.capture(plan, output=output)
    _run_latex(plan, state, output=output)

    if not batch_child and panel is None:
        print_message(_("开始后处理"), "additional")
    delivery.publish(
        plan,
        before,
        mover=state.tools.mro,
        runtime=state.stats.runtime_dict,
        output=output,
    )
    _finish_compile(state, plan)
    if panel is not None:
        panel.postprocess()
    return True


def _mirror_source_subdirs_to_auxdir(state: WorkflowState) -> None:
    """在 auxdir 下预建源码子目录，供 ``\\include`` 写入 partaux。

    TeX Live（Linux/macOS）的 openout 不会像 MiKTeX 那样自动创建
    output-directory 下的子目录：``\\include{chapters/ch2}`` 要打开
    ``<auxdir>/chapters/ch2.aux``，若 ``chapters/`` 不存在就报
    "I can't write on file"。这里把源码中出现的子目录在 auxdir 下镜像空目录。
    """
    root = Path.cwd().resolve()
    auxdir = (root / state.project.auxdir).resolve()
    outdir = (root / state.project.outdir).resolve()
    excluded = (auxdir, outdir)
    for tex in root.rglob("*.tex"):
        tex_path = tex.resolve()
        if any(exc == tex_path or exc in tex_path.parents for exc in excluded):
            continue
        try:
            rel = tex_path.parent.relative_to(root)
        except ValueError:
            continue
        (auxdir / rel).mkdir(parents=True, exist_ok=True)


def _prepare_project_state(state: WorkflowState, plan: BuildPlan, *, output=None) -> None:
    """编译前整理辅助文件：原生目录直接写 auxdir，传统模式先搬到根目录。"""
    if state.build.native_build:
        # 原生目录构建：辅助文件直接由 TeX 写进 auxdir，不再往返搬运（3.7）
        Path(state.project.auxdir).mkdir(parents=True, exist_ok=True)
        Path(state.project.outdir).mkdir(parents=True, exist_ok=True)
        _mirror_source_subdirs_to_auxdir(state)
        console.print(
            "[green]"
            + _("原生目录构建：辅助文件直接写入 %(d)s") % {"d": state.project.auxdir}
            + "[/green]"
        )
        # 切换过 --no-native 的项目根目录会残留同名辅助文件，而 TeX 找输入时
        # 根目录优先于 auxdir —— 不清掉它们，`\printindex` 读到的就是旧 .ind。
        delivery.sweep_stale_root_aux(plan, output=output)
        _repair_truncated_aux_files(state)
        _warn_if_last_compile_interrupted(state)
        return

    # 非 native：上一轮日志仍在 auxdir，必须在搬到根目录之前检查；搬完再查
    # 只会看到根目录的新日志，恢复提示永远不会出现。
    _warn_if_last_compile_interrupted(state)
    runtime_move_aux_root, aux_moved_count, _err = time_count(
        state.tools.mro.move_specific_files, list(plan.aux_files), state.project.auxdir, "."
    )
    state.stats.runtime_dict["move_aux_root"] = runtime_move_aux_root

    aux_exist_count = sum(1 for f in plan.aux_files if Path(f).exists())
    if aux_exist_count == 0:
        console.print("[green]" + _("未检测到已有辅助文件，进行初始化") + "[/green]")
    else:
        console.print(
            "[green]"
            + _("已检测到 %(n)s 个已有辅助文件") % {"n": aux_exist_count}
            + "[/green]"
        )
        # 中断自愈：截断的辅助文件会让后续每次编译都在同一处失败，必须先清掉
        _repair_truncated_aux_files(state)

    if aux_moved_count == 0:
        console.print("[green]" + _("没有检测到可迁移的辅助文件") + "[/green]")
    else:
        console.print(
            "[yellow]"
            + _("已移动 %(n)s 个辅助文件到项目根目录") % {"n": aux_moved_count}
            + "[/yellow]"
        )


def _run_latex(plan: BuildPlan, state: WorkflowState, *, output=None) -> None:
    """调用主编译入口 run，并把运行时计时回填到 CLI 状态。

    批次子项目（``_batch_child``）与投稿包编译段（``submission_pack``）的
    quiet 开关已在 ``_build_plan`` 固化，这里不再重复判断。
    """
    outcome = build_engine.run(
        plan,
        round_callback=state.stats.round_callback,
        output=output,
        failure_reporter=report_failure,
    )
    state.stats.runtime_dict.update(outcome.runtime)


def _finish_compile(
    state: WorkflowState, plan: BuildPlan, *, status: str = "ok",
) -> None:
    """编译结束后的日志分析：保持终端警告 / 错误展示，不自动写报告。

    ``status="skipped"`` 用于“源文件未变、复用上次产物”的路径：仍要读取
    现有 .log 并按原格式展示警告 / 错误。末尾的下一步提示由 pytexlogs
    摘要的页脚统一给出，这里不再自己拼计数或第二个出口。
    """
    curated = is_curated(getattr(state.context, "args", None))
    summary = report_summary(
        state.project.output_name,
        state.project.auxdir,
        root_file=f"{state.project.project_name}.tex",
        translate_fn=set_language("diagnostics"),
        capture=curated,
    )
    state.stats.last_summary = summary
    state.stats.warning_block = (
        render_warning_block(summary) if curated else ""
    )
    if status != "skipped":
        delivery.record_output_digests(plan)
    # 诊断不可用时 errors 必为 0；提示已由 report_summary 渲染（非 curated）
    # 或写入 warning_block（curated）后进入投稿面板，不能在这里静默吞掉。
    if summary.errors and not curated:
        # 错误分组只在上面的失败摘要里展开；成功路径也必须让计数可见，
        # 否则“0 退出码 + 有错误”会被当成完全没问题。
        # 批次子项目 / 投稿包编译段下不在子流程里重复打印，错误收拢到面板块。
        console.print(
            "[dim]" + _("检测到 %(e)s 个错误，详见编译日志中的 ERROR 条目。") % {"e": summary.errors} + "[/dim]"
        )


def _run_preflight(state: WorkflowState):
    """返回阻断性的 preflight 报告；通过时返回 None。"""
    report = check_project(state.project.project_name, Path(), depth=state.build.preflight_depth)
    if report.warnings:
        console.print("[yellow]" + _("编译前检查提示") + "[/yellow]")
        for line in format_report(report, limit=5):
            console.print(f"  {line}")
    if report.errors:
        console.print("[bold red]" + _("编译前检查发现阻断性问题，已停止编译") + "[/bold red]")
        for line in format_report(report, limit=8):
            console.print(f"  [red]{line}[/red]")
        console.print(
            "[dim]"
            + _("确认无误时可在配置中设 [preflight] enabled = false 跳过检查")
            + "[/dim]"
        )
        return report
    return None


def apply_effective_build_plan(args, state: WorkflowState) -> None:
    """把命令行构建参数合进 state，供 ``--explain`` 等只读动作使用。

    与真正编译共用同一套合并逻辑，但不删除旧 SyncTeX、不打印执行期提示，
    保证解释命令零副作用。
    """
    _apply_build_overrides(args, state, side_effects=False)


def _apply_build_overrides(
    args, state: WorkflowState, *, side_effects: bool = True
) -> None:
    """把命令行构建参数合进 state（命令行优先级最高）。

    构建类开关（native / shell_escape / synctex / interaction / 轮次上限）只由
    配置文件驱动；命令行只剩 ``-pa/--pass-arg`` 一项。

    side_effects=False 供只读入口使用。旧 SyncTeX 由归档流程在新 PDF 发布后清理。
    """
    if getattr(args, "extra_args", None):
        state.build.extra_args.extend(str(a) for a in args.extra_args)
    if not state.build.synctex and side_effects:
        console.print(
            "[yellow]"
            + _("SyncTeX 已关闭：本次不生成 .synctex.gz，编辑器将无法正/反向跳转")
            + "[/yellow]"
        )


def _collect_named_index_aux(state: WorkflowState) -> None:
    """把命名索引的产物补进 ``state.project.aux_files``。

    根目录与 auxdir 都会被扫描，主干取自磁盘上真实存在的 ``*.idx``；与 jobname
    同名的那份已在静态列表里，跳过。补进列表后，非 native 的“辅助文件→auxdir”、
    ``-ca`` 清理、``-C`` 递归清理才会认得 ``author.idx`` / ``author.ind``。
    规则本体在 ``core.delivery.named_index_aux``，这里只负责回写 CLI 状态。
    """
    state.project.aux_files = list(
        delivery.named_index_aux(state.project.auxdir, state.project.output_name, state.project.aux_files)
    )


def _repair_truncated_aux_files(state: WorkflowState) -> None:
    """删除被中断的编译留下的截断辅助文件（.aux/.toc/.out/... ）。

    辅助文件刚被搬回项目根目录，此时若某个文件是"写到一半"的状态，
    下一次 LaTeX 会以 ``File ended while scanning use of \\@writefile``
    失败，而且此后每次都会失败 —— 因为坏文件还在原处。这里直接删除，
    让本轮编译完整重建它们。
    """
    repaired = repair_auxiliary_files(
        [Path(), Path(state.project.auxdir)],
        project_name=state.project.output_name,
        logger=state.context.logger,
    )
    if repaired:
        console.print(
            "[yellow]"
            + _("检测到 %(n)s 个被中断的编译留下的损坏辅助文件，已删除并将在本次编译中重建。") % {"n": len(repaired)}
            + "[/yellow]"
        )


def _report_skipped_compile(state: WorkflowState) -> None:
    """源文件未改动时给出明确提示，让用户知道"没编译"是刻意为之。"""
    console.print(
        "[bold green]"
        + _("源文件与上次编译一致，已跳过编译（如需强制重新编译请加 [bold cyan]-f[/bold cyan]）。")
        + "[/bold green]"
    )
    pdf_path = Path(state.project.outdir) / f"{state.project.output_name}.pdf"
    if pdf_path.exists():
        console.print(
            "[green]"
            + _("当前 PDF：%(p)s") % {"p": str(pdf_path)}
            + "[/green]"
        )


def _warn_if_last_compile_interrupted(state: WorkflowState) -> None:
    """检测上次 LaTeX 编译是否被中断，若有则给出黄色警告。

    检测逻辑：
      1. auxdir 里 .log 文件存在（说明有过编译）
      2. 取 .log 最后 3 行，检查是否包含正常完成标记
         - "Output written on ..." (pdf)
         - "No pages of output." (正常无输出也算完成)
         - "Transcript written on ..." (latexmk 等包装的收尾)
      3. 若没有完成标记 ⇒ 上次编译被 Ctrl+C / 崩溃中断
    """
    log_path = Path(state.project.auxdir) / f"{state.project.output_name}.log"
    if not log_path.exists():
        return

    try:
        # 读最后 2KB（足以覆盖结尾标记），避免整文件加载大 log
        with log_path.open("rb") as fh:
            fh.seek(0, 2)  # 移到末尾
            size = fh.tell()
            tail_size = min(2048, size)
            fh.seek(size - tail_size)
            tail_bytes = fh.read()
        tail_text = tail_bytes.decode("utf-8", errors="replace")
    except OSError:
        return

    completion_markers = (
        "Output written on",
        "No pages of output",
        "Transcript written on",
        )
    if not any(marker in tail_text for marker in completion_markers):
        console.print(
            "[yellow]"
            + _("警告：检测到上次编译可能被中断，辅助文件可能不完整。")
            + _("建议先运行 [bold cyan]pytexmk -c[/bold cyan] 清理后再重试。")
            + "[/yellow]"
        )
