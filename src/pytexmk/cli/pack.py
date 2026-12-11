"""PyTeXMK CLI 投稿包编排：``-sp`` 的预检、打包与验证调度。"""

import time
from pathlib import Path

from ..base.console import presenter
from ..base.i18n import set_language
from ..base.messages import print_message, suppressed_output
from .pack_state import SubmissionContext
from .pack_view import render_missing_fls, render_submission_panel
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


def prepare_submission(args, state: WorkflowState) -> SubmissionContext:
    """收集打包参数与输出开关；不触发任何编译或文件写入。"""
    verbose = bool(getattr(args, "verbose", False))
    return SubmissionContext(
        args=args,
        state=state,
        root=Path().resolve(),
        submit_dir=state.submission.submission_output_dir,
        sanitize=not state.submission.submission_keep_preamble,
        verbose=verbose,
        quiet=not verbose,
        started=time.perf_counter(),
    )


def run_submission_validation(ctx: SubmissionContext):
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
        render_missing_fls(ctx, exc)

    ctx.elapsed = time.perf_counter() - ctx.started
    return result


def run_submission_pack(args, state: WorkflowState) -> None:
    """生成投稿 zip，打印摘要；正文不做自动转换，问题在面板下方逐条报出。"""
    ctx = prepare_submission(args, state)
    result = run_submission_validation(ctx)
    render_submission_panel(ctx, result)
