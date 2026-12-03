"""PyTeXMK CLI 分派工作流：入口串接各阶段，具体实现见同目录 cli_* 模块。"""

import argparse
from collections.abc import Callable
from pathlib import Path

from ..config import ConfigParser
from ..language import set_language
from ..logger_config import setup_logger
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
    state = cli_context.build(args, cp, logger)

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


def _print_subproject_panel(record: dict, path: str | None) -> None:
    """单个子项目的结果条幅：分步分类头 + KV 结果行，收尾白线。

    主文件/引擎由子流程内部解析，批次侧不重复定位；拿不到的行整行不显示。
    """
    from ..ui_messages import category_header, panel_kv, panel_rule

    category_header(_("预检"))
    if path:
        panel_kv(_("路径"), path, value_style="dim")

    category_header(_("编译"))
    panel_kv(_("用时"), f"{record['elapsed']:.2f} s", value_style="dim")

    category_header(_("产物归位"))
    if record["ok"]:
        panel_kv(_("结果"), _("成功"), value_style="green")
    else:
        panel_kv(_("结果"), _("编译失败"), value_style="red")
    if record["log_rel"] is not None:
        panel_kv(_("诊断日志"), record["log_rel"], value_style="dim")

    if record["error"]:
        category_header(_("错误"))
        panel_kv(_("错误"), record["error"], value_style="red")

    console.print()
    panel_rule("=", style="white")


def _run_all_subprojects(args, cp, logger) -> None:
    """``-ap/--all-subprojects``：逐个编译子项目，任一失败不中断其余项目。"""
    import contextlib
    import copy
    import time

    from ..lifecycle import EXIT_COMPILE_FAILED, EXIT_ERROR, exit_pytexmk
    from ..timing import pair_stats_table
    from ..ui_messages import category_header, panel_kv, panel_rule, print_message

    config = cp.load_config(Path())
    subprojects = config.get("subprojects") or {}
    if not isinstance(subprojects, dict) or not subprojects:
        logger.error(_("根配置里没有 [subprojects] 清单，无法批量编译；可先运行 pytexmk -ls"))
        exit_pytexmk(EXIT_ERROR)

    original_cwd = Path.cwd()
    records: list[dict] = []
    first_failure_code: int | None = None

    print_message(
        _("开始批量编译子项目 · %(n)s 项") % {"n": len(subprojects)}, "additional"
    )

    # 按 `.pytexmkrc` 里 [subprojects] 的书写顺序执行（README 承诺的顺序）。
    for name, rel in subprojects.items():
        sub_args = copy.copy(args)
        sub_args.subproject = name
        sub_args.all_subprojects = False
        sub_args._batch_child = True
        # 子项目绝不能继承 -ap 的 watch：否则第一个子项目进入 watch_loop
        # 后不再返回，批量编译永远走不到第二个。
        sub_args.watch = False
        sub_args.document = None

        # 子项目条幅版式不变，配色沿用“1 次 X 编译”（running 黄粗线）；
        # 批次标题走 additional 蓝粗线，两者仅按颜色区分层级。
        print_message(_("子项目 · %(name)s") % {"name": name}, "running")

        with contextlib.chdir(original_cwd):
            started = time.perf_counter()
            ok = True
            error = ""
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

            log_path = original_cwd / "Auxiliary" / f"{name}.log"
            log_rel = log_path.relative_to(original_cwd).as_posix() if log_path.exists() else None
            record = {
                "name": name,
                "ok": ok,
                "elapsed": elapsed,
                "log_rel": log_rel,
                "error": error,
                "path": str(rel) if rel else None,
            }
            records.append(record)
            _print_subproject_panel(record, record["path"])

    # 汇总时长表：只列子项目级用时，不进退出码；无“跳过”条目。
    entries = [(r["name"], f"{r['elapsed']:.2f} s") for r in records]
    pair_stats_table(
        _("批量编译汇总"),
        entries,
        item_label=_("子项目"),
        value_label=_("运行时长"),
    )

    succeeded = [r for r in records if r["ok"]]
    failed = [r for r in records if not r["ok"]]
    total = sum(r["elapsed"] for r in records)
    panel_kv(_("成功"), f"{len(succeeded)} 个")
    panel_kv(_("失败"), f"{len(failed)} 个", value_style="red" if failed else "green")
    panel_kv(_("总用时"), f"{total:.2f} s", value_style="dim")

    if failed:
        category_header(_("失败"), f"{len(failed)}")
        for r in failed:
            panel_kv(r["name"], _("编译失败"), value_style="red")
            if r["log_rel"] is not None:
                panel_kv(_("诊断日志"), r["log_rel"], value_style="dim")
            if r["error"]:
                panel_kv(_("错误"), r["error"], value_style="red")

    console.print()
    panel_rule("=", style="white")

    if failed:
        print_message(_("批量编译存在失败子项目"), "error")
        exit_pytexmk(first_failure_code or EXIT_COMPILE_FAILED)
    print_message(_("批量编译完成"), "success")
    exit_pytexmk()
