"""PyTeXMK CLI 分派工作流：入口串接各阶段，具体实现见同目录 cli_* 模块。"""

import argparse
from collections.abc import Callable
from pathlib import Path

from ..config import ConfigParser
from ..language import set_language
from ..logger_config import setup_logger
from ..ui_messages import (
    category_header,
    panel_kv,
    panel_rule,
    print_message,
    suppressed_output,
)
from ..ui_theme import console
from ..version import __version__
from . import cli_compile, cli_context, cli_early
from .cli_state import WorkflowState

_ = set_language("cli_workflow")


def run_workflow(
    args: argparse.Namespace,
    *,
    before_build: Callable[[WorkflowState], None] | None = None,
) -> None:
    """PyTeXMK 主流程：早退出子命令 → 上下文解析 → 编译分派 → 收尾。"""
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
        _run_all_subprojects(args, cp, logger)
        return

    # --watch：先完整跑一次，再轮询源码变化；退出条件只有 Ctrl+C
    if getattr(args, "watch", False):
        from .cli_watch import watch_loop

        watch_loop(args)
        return

    # 上下文解析与「配置文件」层参数合并（-pv FILE 会在这一步预览后退出）
    root_cwd = Path.cwd()
    state = cli_context.build(args, cp, logger)
    state.root_cwd = root_cwd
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
            cli_context.resolve_clean_target(args, state)
            cli_context.apply_magic_comments(state)
            cli_compile.clean_recursive(args, state)
        else:
            cli_context.resolve_target(args, state)
            cli_context.apply_magic_comments(state)
            cli_compile.clean_main(args, state)
        return

    cli_context.resolve_target(args, state)
    cli_context.apply_magic_comments(state)

    # -r：只从最近一次编译日志生成报告，不进入编译流程。
    if getattr(args, "report", False):
        from .cli_report import handle as report_handle

        report_handle(state)
        return

    # -e/--explain 只读配置，不应被 -c 等清理动作抢先执行
    if getattr(args, "explain", False):
        from .cli_config import explain

        # 解释的是“真正会执行的计划”：命令行的构建覆盖项（目前只有 -pa）必须与
        # 编译共用同一套合并逻辑，否则 explain 显示的是配置默认值，实际编译又是另一套。
        cli_compile.apply_effective_build_plan(args, state)
        explain(state)
        return

    if before_build is not None:
        before_build(state)
    if state.project_name:
        cli_compile.run(args, state)

    cli_compile.finalize(state)


def _run_all_subprojects(args, cp, logger) -> None:
    """``-ap/--all-subprojects``：逐个编译子项目，任一失败不中断其余项目。"""
    import contextlib
    import copy
    import time

    from ..lifecycle import EXIT_COMPILE_FAILED, EXIT_ERROR, exit_pytexmk
    from ..subproject_scanner import has_magic
    from ..timing import pair_stats_table, print_elapsed

    original_cwd = Path.cwd()
    started_batch = time.perf_counter()
    config = cp.load_config(original_cwd)
    subprojects = config.get("subprojects") or {}
    targets = [(name, name) for name in subprojects] if isinstance(subprojects, dict) else []
    document = getattr(args, "document", None)
    has_root_main = any(path.is_file() and has_magic(path) for path in original_cwd.glob("*.tex"))
    if document or has_root_main:
        targets.insert(0, (_("主项目"), None))
    if not targets:
        logger.error(_("未找到主文件或子项目，无法批量编译"))
        exit_pytexmk(EXIT_ERROR)

    records = []
    first_failure_code: int | None = None
    print_message(_("开始批量编译 · %(n)s 项") % {"n": len(targets)}, "additional")

    for name, alias in targets:
        sub_args = copy.copy(args)
        sub_args.subproject = alias
        sub_args.all_subprojects = False
        sub_args._batch_child = True
        sub_args._batch_state = None
        # 子项目绝不能继承 -ap 的 watch：否则第一个子项目进入 watch_loop
        # 后不再返回，批量编译永远走不到第二个。
        sub_args.watch = False
        sub_args.document = document if alias is None else None

        # 子项目条幅版式不变，配色沿用“1 次 X 编译”（running 黄粗线）；
        # 批次标题走 additional 蓝粗线，两者仅按颜色区分层级。
        print_message(_("子项目 · %(name)s") % {"name": name} if alias else name, "running")

        with contextlib.chdir(original_cwd):
            started = time.perf_counter()
            ok = True
            error = ""
            # 批次子项目的逐条命令/警告摘要收拢进末尾三阶段面板，子流程自身的
            # 终端回显默认静默；-vb 详细模式恢复完整命令/逐轮回显便于排查。
            quiet = not bool(getattr(args, "verbose", False))
            with suppressed_output(quiet):
                try:
                    run_workflow(sub_args)
                except SystemExit as exc:
                    code = int(exc.code or 0)
                    ok = code == 0
                    if not ok and first_failure_code is None:
                        first_failure_code = code
                except Exception as exc:  # 子流程异常也继续编其余项目
                    logger.exception("子项目 %s 编译异常", name)
                    ok = False
                    error = str(exc)
                    if first_failure_code is None:
                        first_failure_code = EXIT_COMPILE_FAILED
            elapsed = time.perf_counter() - started

            state = getattr(sub_args, "_batch_state", None)
            log_rel = None
            if not ok and state is not None and state.work_root and state.output_name:
                log = Path(state.auxdir) / f"{state.output_name}.log"
                path = state.work_root / log
                if path.is_file():
                    log_rel = (
                        path.relative_to(original_cwd).as_posix()
                        if path.is_relative_to(original_cwd)
                        else path.as_posix()
                    )
            records.append((name, ok, elapsed, error, log_rel))

    failed = [record for record in records if not record[1]]
    left_entries = [(name, f"{elapsed:.2f} s") for name, _, elapsed, _, _ in records]
    right_entries = [
        (_("成功"), _("%(n)s 个") % {"n": len(records) - len(failed)}),
        (_("失败"), _("%(n)s 个") % {"n": len(failed)}),
    ]

    if not failed:
        # 全部成功：先出 ▓ 完成横幅，再上双列汇总表。
        print_message(_("批量编译完成"), "success")

    pair_stats_table(
        _("PyTeXMK 批量编译汇总"),
        left_entries,
        item_label=_("项目"),
        value_label=_("运行时长"),
        right_entries=right_entries,
        right_item_label=_("统计项"),
        right_value_label=_("数值"),
    )

    print_elapsed(time.perf_counter() - started_batch)

    if failed:
        category_header(_("失败"), f"{len(failed)}")
        for name, _ok, _elapsed, error, log_rel in failed:
            panel_kv(name, _("编译失败"), value_style="red")
            if log_rel:
                panel_kv(_("诊断日志"), log_rel, value_style="dim")
            if error:
                panel_kv(_("错误"), error, value_style="red")
        console.print()
        panel_rule("=", style="white")
    exit_pytexmk(first_failure_code or 0)
