"""PyTeXMK CLI 分派工作流：入口串接各阶段，具体实现见同目录 cli_* 模块。"""

import argparse
import logging
from collections.abc import Callable
from pathlib import Path

from ..base.console import console, setup_logger
from ..base.errors import PyTeXMKError
from ..base.exit import exit_pytexmk
from ..base.i18n import set_language
from ..base.version import __version__
from ..config import ConfigParser
from . import bootstrap, cli_batch, cli_early, cli_watch
from . import build as cli_build
from . import clean as cli_clean
from .output import RichOutput
from .state import WorkflowState

_ = set_language("cli_workflow")


def run_workflow(
    args: argparse.Namespace,
    *,
    before_build: Callable[[WorkflowState], None] | None = None,
) -> None:
    """PyTeXMK 主流程：早退出子命令 → 上下文解析 → 编译分派 → 收尾。

    core 层用 ``PyTeXMKError(code)`` 表达"以该退出码结束"，这里统一收口：
    先按旧实现补打尚未输出的原因行，再由 ``exit_pytexmk`` 打出退出码说明并
    终止进程——终端输出顺序与改造前逐行一致。
    """
    try:
        _run_workflow(args, before_build=before_build)
    except PyTeXMKError as exc:
        if exc.message:
            logging.getLogger(__name__).error(exc.message)
        exit_pytexmk(exc.code)


def _run_workflow(
    args: argparse.Namespace,
    *,
    before_build: Callable[[WorkflowState], None] | None = None,
) -> None:
    # 批量子项目是子流程：版本两行只在批次开头打一次，子流程不再重复。
    if not getattr(args, "_batch_child", False):
        console.print(
            _("PyTeXMK 版本: %(version)s")
            % {"version": f"[i bold green]{__version__}[/i bold green]"}
        )
        console.print(_("[bold green]PyTeXMK 开始运行...[/bold green]"))

    logger = setup_logger(bool(args.verbose))
    cp = ConfigParser()

    # 早退出子命令：-i / -iu / -ls / --show-config，命中后直接结束进程
    cli_early.handle(args, cp, logger)

    # -ap：按根配置 [subprojects] 逐个编译，最后汇总失败项
    if getattr(args, "all_subprojects", False):
        cli_batch.run_all_subprojects(
            args,
            cp,
            logger,
            runner=run_workflow,
            watch_runner=cli_watch.watch_all_subprojects,
        )
        return

    # --watch：先完整跑一次，再轮询源码变化；退出条件只有 Ctrl+C
    if getattr(args, "watch", False):
        cli_watch.watch_loop(args, runner=run_workflow)
        return

    # 上下文解析与「配置文件」层参数合并（-pv FILE 会在这一步预览后退出）
    root_cwd = Path.cwd()
    state = bootstrap.bootstrap(args, cp, logger)
    state.context.root_cwd = root_cwd
    output = RichOutput()
    # 回挂 state 供批次子项目（-ap）读取解析后的主文件/引擎/诊断计数；
    # 单独编译不读该属性，不影响既有流程。
    args._batch_state = state

    # -c/-C：只清当前主文件（-C 额外到根目录并删输出）；找不到唯一主文件时退出 1。
    # -ca/-Ca：递归全项目，不要求唯一主文件；-Ca 能确定主文件时才删输出。
    # 四种清理方式互斥（parse_args 已拦截多选）；清理完成即收尾退出，不再继续编译。
    clean_requested = (
        args.clean
        or args.clean_out
        or args.clean_recursive
        or args.clean_recursive_out
    )
    recursive_clean = args.clean_recursive or args.clean_recursive_out
    clean_only = clean_requested and not getattr(args, "explain", False)
    if clean_only:
        if recursive_clean:
            bootstrap.resolve_clean_target(args, state)
            bootstrap.apply_magic_comments(state)
            cli_clean.clean_recursive(args, state)
        else:
            bootstrap.resolve_target(args, state, output=output)
            bootstrap.apply_magic_comments(state)
            cli_clean.clean_main(args, state)
        return

    bootstrap.resolve_target(args, state, output=output)
    bootstrap.apply_magic_comments(state)

    # -r：只从最近一次编译日志生成报告，不进入编译流程。
    if getattr(args, "report", False):
        from .cli_report import handle as report_handle

        report_handle(state)
        return

    # -e/--explain 只读配置，不应被 -c 等清理动作抢先执行
    if getattr(args, "explain", False):
        from .inspect import explain

        # 解释的是“真正会执行的计划”：命令行的构建覆盖项（目前只有 -pa）必须与
        # 编译共用同一套合并逻辑，否则 explain 显示的是配置默认值，实际编译又是另一套。
        cli_build.apply_effective_build_plan(args, state)
        explain(state)
        return

    if before_build is not None:
        before_build(state)
    if state.project.project_name:
        cli_build.run(args, state, output=output)

    cli_build.finalize(state)
