"""PyTeXMK CLI 分派工作流：入口串接各阶段，具体实现见同目录 cli_* 模块。"""

import argparse
import logging
from collections.abc import Callable
from pathlib import Path

from ..base.console import console, setup_logger
from ..base.exit import PyTeXMKError, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import (
    category_header,
    panel_kv,
    panel_rule,
    print_message,
    suppressed_output,
)
from ..base.version import __version__
from ..config import ConfigParser
from . import bootstrap, cli_early
from . import build as cli_build
from . import clean as cli_clean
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
        _run_all_subprojects(args, cp, logger)
        return

    # --watch：先完整跑一次，再轮询源码变化；退出条件只有 Ctrl+C
    if getattr(args, "watch", False):
        from .cli_watch import watch_loop

        watch_loop(args)
        return

    # 上下文解析与「配置文件」层参数合并（-pv FILE 会在这一步预览后退出）
    root_cwd = Path.cwd()
    state = bootstrap.bootstrap(args, cp, logger)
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
            bootstrap.resolve_clean_target(args, state)
            bootstrap.apply_magic_comments(state)
            cli_clean.clean_recursive(args, state)
        else:
            bootstrap.resolve_target(args, state)
            bootstrap.apply_magic_comments(state)
            cli_clean.clean_main(args, state)
        return

    bootstrap.resolve_target(args, state)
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
    if state.project_name:
        cli_build.run(args, state)

    cli_build.finalize(state)


def _batch_targets(args, cp, original_cwd: Path):
    """返回 [(显示名, 子项目别名)]，根主项目别名固定为 None。"""
    from ..core.subprojects import has_magic

    config = cp.load_config(original_cwd)
    subprojects = config.get("subprojects") or {}
    targets = [(name, name) for name in subprojects] if isinstance(subprojects, dict) else []
    document = getattr(args, "document", None)
    has_root_main = any(path.is_file() and has_magic(path) for path in original_cwd.glob("*.tex"))
    if document or has_root_main:
        targets.insert(0, (_("主项目"), None))
    return targets, document


def _run_parallel_subprojects(args, targets, document, original_cwd: Path, logger):
    """用独立子进程并发编译多个子项目；结果保持原始顺序。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from ..base.exit import EXIT_COMPILE_FAILED, EXIT_ERROR
    from . import cli_batch

    jobs = min(max(1, int(getattr(args, "jobs", 1) or 1)), len(targets))
    verbose = bool(getattr(args, "verbose", False))
    print_message(
        _("开始批量编译 · %(n)s 项 · 并发 %(j)s") % {"n": len(targets), "j": jobs},
        "additional",
    )

    results: list[cli_batch.BatchResult | None] = [None] * len(targets)
    first_failure_code: int | None = None
    tasks: list[dict] = []

    for index, (name, alias) in enumerate(targets):
        print_message(
            _("子项目 · %(name)s") % {"name": name} if alias else name,
            "running",
        )
        child = cli_batch.make_child_args(args, alias=alias, document=document)
        tasks.append(
            {
                "index": index,
                "task_id": index,
                "name": name,
                "child": child,
                "cwd": str(original_cwd),
                "argv": cli_batch.build_child_argv(child),
            }
        )

    def _record(index: int, result: cli_batch.BatchResult) -> None:
        nonlocal first_failure_code
        results[index] = result
        if not result.ok and first_failure_code is None:
            first_failure_code = result.code or EXIT_COMPILE_FAILED
        if result.output and (verbose or not result.ok):
            console.print(cli_batch.tail_output(result.output), markup=False, highlight=False)

    pool = None
    try:
        pool = cli_batch.BatchWorkerPool(jobs, logger)
    except Exception as exc:  # worker 启动失败：整批回退到原有一次性子进程
        logger.warning("批处理 worker 不可用，回退一次性子进程: %s", exc)

    if pool is not None:
        try:
            for task in tasks:
                task["log"] = str(pool.task_log_path(task["index"]))
            for index, result in pool.iter_results(tasks):
                _record(index, result)
        except Exception as exc:
            logger.warning("批处理 worker 执行异常，未完成任务回退: %s", exc)
        finally:
            pool.close()

    # worker 池未启动、或极端情况下丢失结果：只对缺失项回退，避免重复编译。
    missing = [task for task in tasks if results[task["index"]] is None]
    if missing:
        if len(missing) == 1:
            task = missing[0]
            _record(task["index"], cli_batch.run_child(task["name"], task["child"], original_cwd))
        else:
            with ThreadPoolExecutor(max_workers=min(jobs, len(missing))) as fallback_pool:
                futures = {
                    fallback_pool.submit(
                        cli_batch.run_child,
                        task["name"],
                        task["child"],
                        original_cwd,
                    ): task["index"]
                    for task in missing
                }
                for future in as_completed(futures):
                    index = futures[future]
                    try:
                        result = future.result()
                    except Exception as exc:
                        name = targets[index][0]
                        logger.exception("子项目 %s 回退执行异常", name)
                        result = cli_batch.BatchResult(
                            name=name,
                            ok=False,
                            elapsed=0.0,
                            code=EXIT_ERROR,
                            error=str(exc),
                        )
                    _record(index, result)

    records = []
    for index, (name, _alias) in enumerate(targets):
        result = results[index]
        # 理论上不会缺；保留兜底，避免汇总面板因单个结果丢失而崩。
        if result is None:
            result = cli_batch.BatchResult(
                name=name,
                ok=False,
                elapsed=0.0,
                code=EXIT_ERROR,
                error=_("未收到子进程结果"),
            )
        records.append((name, result.ok, result.elapsed, result.error, None))
    return records, first_failure_code


def _run_all_subprojects(args, cp, logger) -> None:
    """``-ap/--all-subprojects``：逐个或并发编译子项目，任一失败不中断其余项目。"""
    import contextlib
    import time

    from ..base.exit import EXIT_COMPILE_FAILED, EXIT_ERROR, exit_pytexmk
    from ..base.timing import pair_stats_table, print_elapsed

    original_cwd = Path.cwd()
    started_batch = time.perf_counter()
    targets, document = _batch_targets(args, cp, original_cwd)
    if not targets:
        logger.error(_("未找到主文件或子项目，无法批量编译"))
        exit_pytexmk(EXIT_ERROR)

    # -ap -w：监听根项目和全部子项目，只重编发生变化的项目。
    if getattr(args, "watch", False):
        from .cli_watch import watch_all_subprojects

        watch_all_subprojects(args, targets, document, original_cwd)
        return

    jobs = max(1, int(getattr(args, "jobs", 1) or 1))
    if jobs > 1 and len(targets) > 1:
        records, first_failure_code = _run_parallel_subprojects(
            args, targets, document, original_cwd, logger
        )
    else:
        print_message(_("开始批量编译 · %(n)s 项") % {"n": len(targets)}, "additional")
        records = []
        first_failure_code = None
        from . import cli_batch

        for name, alias in targets:
            # 子项目参数与并发路径共用同一份构造逻辑，保证两条路径旗标一致。
            sub_args = cli_batch.make_child_args(args, alias=alias, document=document)

            # 子项目条幅版式不变，配色沿用“1 次 X 编译”（running 黄粗线）；
            # 批次标题走 additional 蓝粗线，两者仅按颜色区分层级。
            print_message(
                _("子项目 · %(name)s") % {"name": name} if alias else name, "running"
            )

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
