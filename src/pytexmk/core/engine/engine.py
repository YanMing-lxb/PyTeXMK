"""主编译流程编排入口。

模块职责边界（五层架构 core 层）：
    1. ``run(plan)`` 的参数归一化、编译模型组装与草稿模式自愈。
    2. 收敛循环实现已下沉到 ``core.engine.compilation_loop.CompilationLoop``。
  调用依赖关系拓扑：
    cli.cli_compile 组装 ``BuildPlan`` 后调用 ``run(plan)``；
    core.engine.runner.CompileLaTeX 执行真实子进程，core.detection 负责六维检测。
"""

from dataclasses import replace

from pytexmk.base.output import NULL_OUTPUT, OutputPort
from pytexmk.base.timing import ordinal
from pytexmk.core.project import MainFileOperation

from ..shared.build_key import DEFAULT_MAX_EXTRA_COMPILATIONS, build_key
from ..shared.deps import iter_tex_sources
from ..shared.plan import BuildPlan
from .compilation_loop import (
    BuildOutcome,
    CompilationLoop,
    build_options,
)
from .convergence import ACTIONABLE_DIMS
from .runner import (
    CompileLaTeX,
    detect_shell_escape,
    normalize_shell_escape_flag,
)

__all__ = [
    "ACTIONABLE_DIMS",
    "BuildOutcome",
    "CompilationLoop",
    "DEFAULT_MAX_EXTRA_COMPILATIONS",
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

    # 草稿状态跟着**这一次构建**走：进程内可能先后编译多个项目（批处理 worker、
    # 未来的库调用方），模块级单例会把上一个项目的 modified/marker 带进来。
    # DraftManager 在 enable 时自行注册 atexit，异常退出仍有兜底。
    draft_manager = MainFileOperation()

    # 从改写草稿到编译结束都放进 try：``draft_model`` 内部虽然把常见异常都
    # 转成了日志，但 Ctrl+C/KeyboardInterrupt 仍可能在“已写源码、未注册
    # atexit”的窗口里逸出；此时也必须走 restore，不能把 draft 留在仓库里。
    try:
        # draft=True：加 draft 并写跨进程标记；draft=False：消费上次崩溃留下的
        # 标记（没有标记就不碰作者的 documentclass）。
        draft_manager.draft_model(plan.project_name, enabled=plan.draft, auxdir=plan.auxdir)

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
        draft_manager.restore_draft()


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
