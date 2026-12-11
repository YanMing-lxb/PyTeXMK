"""主编译流程编排入口。

模块职责边界（五层架构 core 层）：
    1. ``run(plan)`` 的参数归一化、编译模型组装与草稿模式自愈。
    2. 收敛循环实现已下沉到 ``core.compilation_loop.CompilationLoop``。
  调用依赖关系拓扑：
    cli.cli_compile 组装 ``BuildPlan`` 后调用 ``run(plan)``；
    core.runner.CompileLaTeX 执行真实子进程，core.detector 负责六维检测。
"""

from dataclasses import replace

from pytexmk.base.output import NULL_OUTPUT, OutputPort
from pytexmk.base.timing import ordinal
from pytexmk.core.project import MainFileOperation

from .compilation_loop import (
    ACTIONABLE_DIMS,
    BuildOutcome,
    CompilationLoop,
    ToolRunner,
    accumulate_tool_time,
    build_key,
    build_options,
    convergence_stop_reason,
    extra_round_allowed,
    first_round_stop_reason,
    has_actionable_work,
    persist_build_state,
    run_pythontex_if_present,
    run_xdv_if_needed,
)
from .deps import iter_tex_sources
from .plan import BuildPlan
from .runner import (
    CompileLaTeX,
    detect_shell_escape,
    normalize_shell_escape_flag,
)

# 兼容旧模块内私有名；实现只在 compilation_loop，engine 不再重复定义。
_ToolRunner = ToolRunner
_accumulate_tool_time = accumulate_tool_time
_convergence_stop_reason = convergence_stop_reason
_extra_round_allowed = extra_round_allowed
_first_round_stop_reason = first_round_stop_reason
_has_actionable_work = has_actionable_work
_persist_build_state = persist_build_state
_run_pythontex_if_present = run_pythontex_if_present
_run_xdv_if_needed = run_xdv_if_needed

MFO = MainFileOperation()  # 实例化 MainFileOperation 类

#: 额外编译轮次的安全上限默认值。每轮编译都通过 ``RUN(max_extra=...)``
#: 解析成局部值传进编译主体，不在模块级保存可变状态。
DEFAULT_MAX_EXTRA_COMPILATIONS = 8

__all__ = [
    "ACTIONABLE_DIMS",
    "BuildOutcome",
    "CompilationLoop",
    "DEFAULT_MAX_EXTRA_COMPILATIONS",
    "_ToolRunner",
    "_accumulate_tool_time",
    "_convergence_stop_reason",
    "_extra_round_allowed",
    "_first_round_stop_reason",
    "_has_actionable_work",
    "_persist_build_state",
    "_run_pythontex_if_present",
    "_run_xdv_if_needed",
    "build_key",
    "build_options",
    "run",
]


def _ordinal(n: int) -> str:
    """1 → "1st"、2 → "2nd"、11 → "11th"；实现见 ``timing.ordinal``。"""
    return ordinal(n)


def run(
    plan: BuildPlan,
    *,
    round_callback=None,
    output: OutputPort | None = None,
    failure_reporter=None,
) -> BuildOutcome:
    """主编译唯一入口：草稿模式、多轮 LaTeX/Bib/Index 编译、统计时长。

    全部输入来自 ``plan``；返回 ``BuildOutcome`` 只做事实汇报，不参与判定。
    ``shell_escape="auto"`` 在这里一次性解析成 bool 并写回计划，后续
    （编译、构建指纹）读到的都是同一个生效值，不会出现“探测一次、落盘另一个”。
    """
    out = output or NULL_OUTPUT
    max_extra = DEFAULT_MAX_EXTRA_COMPILATIONS if plan.max_extra is None else int(plan.max_extra)

    if str(plan.shell_escape).lower() == "auto":
        shell_escape = detect_shell_escape(iter_tex_sources(plan.project_name))
    else:
        shell_escape = normalize_shell_escape_flag(plan.shell_escape)
    plan = replace(plan, shell_escape=shell_escape)

    # draft=True：加 draft 并写跨进程标记；draft=False：消费上次崩溃留下的
    # 标记（没有标记就不碰作者的 documentclass）。
    MFO.draft_model(plan.project_name, enabled=plan.draft, auxdir=plan.auxdir)

    # 编译前的准备工作
    paths = plan.derive()
    compile_model = CompileLaTeX(
        plan.project_name,
        plan.engine,
        list(plan.out_files),
        list(plan.aux_files),
        plan.outdir,
        plan.auxdir,
        non_quiet=plan.non_quiet,
        shell_escape=plan.shell_escape,
        synctex=plan.synctex,
        native=plan.native,
        extra_args=list(plan.extra_args),
        interaction=plan.interaction,
        jobname=paths.jobname,
        index_options=plan.index,
        output=out,
        failure_reporter=failure_reporter,
    )
    detector = compile_model.detector

    try:
        return _run_impl(
            plan,
            compile_model,
            detector,
            max_extra=max_extra,
            round_callback=round_callback,
            output=out,
        )
    finally:
        # C3：草稿模式必须自愈。无论是正常结束、编译失败调用 exit_pytexmk，
        # 还是 Ctrl+C，源文件都要恢复原样，绝不能把 draft 选项留在用户仓库里。
        MFO.restore_draft()


def _run_impl(
    plan: BuildPlan,
    compile_model,
    detector,
    *,
    max_extra,
    round_callback=None,
    output: OutputPort | None = None,
) -> BuildOutcome:
    """``run`` 的实际主体；轮次细节由 ``CompilationLoop`` 承担。"""
    loop = CompilationLoop(
        plan,
        compile_model,
        detector,
        max_extra=max_extra,
        round_callback=round_callback,
        output=output,
    )
    return loop.run()
