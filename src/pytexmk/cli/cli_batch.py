"""批量编译的子进程命令构造与执行。

``-ap --jobs N`` 不在父进程里直接调用 ``run_workflow``：每个子项目都需要独立的
``cwd``、控制台和 TeX 子进程环境。串行路径保持原来的进程内实现；并发路径使用
独立 Python/PyInstaller 进程，避免线程间争用全局工作目录。

命令构造、worker 池与日志尾部读取分别由 :mod:`pytexmk.cli.batch_command` /
:mod:`pytexmk.cli.batch_worker` / :mod:`pytexmk.cli.batch_io` 提供；本模块保留调度与汇总。
"""

from __future__ import annotations

import contextlib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ..base.console import console
from ..base.exit import EXIT_COMPILE_FAILED, EXIT_ERROR, exit_pytexmk
from ..base.i18n import set_language
from ..base.messages import (
    category_header,
    panel_kv,
    panel_rule,
    print_message,
    suppressed_output,
)
from ..core.project.subprojects import has_magic
from .batch_command import BatchResult, build_child_argv, make_child_args
from .batch_io import tail_output
from .batch_worker import BatchWorkerPool, run_child
from .timing_view import pair_stats_table, print_elapsed

_ = set_language("cli_workflow")




def _batch_targets(args, cp, original_cwd: Path):
    """返回 [(显示名, 子项目别名)]，根主项目别名固定为 None。"""

    config = cp.load_config(original_cwd)
    subprojects = config.get("subprojects") or {}
    targets = [(name, name) for name in subprojects] if isinstance(subprojects, dict) else []
    document = getattr(args, "document", None)
    has_root_main = any(path.is_file() and has_magic(path) for path in original_cwd.glob("*.tex"))
    if document or has_root_main:
        targets.insert(0, (_("主项目"), None))
    return targets, document


def _build_parallel_tasks(args, targets, document, original_cwd: Path) -> list[dict]:
    """构造并发任务，并为每个目标打印进度条幅。"""
    tasks: list[dict] = []
    for index, (name, alias) in enumerate(targets):
        print_message(
            _("子项目 · %(name)s") % {"name": name} if alias else name,
            "running",
        )
        child = make_child_args(args, alias=alias, document=document)
        tasks.append(
            {
                "index": index,
                "task_id": index,
                "name": name,
                "child": child,
                "cwd": str(original_cwd),
                "argv": build_child_argv(child),
            }
        )
    return tasks


def _drain_worker_pool(pool, tasks: list[dict], record, logger) -> None:
    """把 worker 结果逐条交给汇总回调；异常只记录，缺失项稍后回退。"""
    try:
        for task in tasks:
            task["log"] = str(pool.task_log_path(task["index"]))
        for index, result in pool.iter_results(tasks):
            record(index, result)
    except Exception as exc:
        logger.warning(_("批处理 worker 执行异常，未完成任务回退: %(e)s") % {"e": exc})
    finally:
        pool.close()


def _fallback_missing(
    tasks: list[dict],
    results: list[BatchResult | None],
    targets,
    jobs: int,
    original_cwd: Path,
    record,
    logger,
) -> None:
    """只对 worker 池丢失结果的任务回退，避免重复编译。"""
    missing = [task for task in tasks if results[task["index"]] is None]
    if not missing:
        return
    if len(missing) == 1:
        task = missing[0]
        record(task["index"], run_child(task["name"], task["child"], original_cwd))
        return

    with ThreadPoolExecutor(max_workers=min(jobs, len(missing))) as fallback_pool:
        futures = {
            fallback_pool.submit(
                run_child,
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
                logger.exception(_("子项目 %(name)s 回退执行异常") % {"name": name})
                result = BatchResult(
                    name=name,
                    ok=False,
                    elapsed=0.0,
                    code=EXIT_ERROR,
                    error=str(exc),
                )
            record(index, result)


def _parallel_records(targets, results: list[BatchResult | None]) -> list[tuple]:
    records = []
    for index, (name, _alias) in enumerate(targets):
        result = results[index]
        # 理论上不会缺；保留兜底，避免汇总面板因单个结果丢失而崩。
        if result is None:
            result = BatchResult(
                name=name,
                ok=False,
                elapsed=0.0,
                code=EXIT_ERROR,
                error=_("未收到子进程结果"),
            )
        records.append((name, result.ok, result.elapsed, result.error, None))
    return records


def _run_parallel_subprojects(args, targets, document, original_cwd: Path, logger):
    """用独立子进程并发编译多个子项目；结果保持原始顺序。"""

    jobs = min(max(1, int(getattr(args, "jobs", 1) or 1)), len(targets))
    verbose = bool(getattr(args, "verbose", False))
    print_message(
        _("开始批量编译 · %(n)s 项 · 并发 %(j)s") % {"n": len(targets), "j": jobs},
        "additional",
    )

    results: list[BatchResult | None] = [None] * len(targets)
    first_failure_code: int | None = None
    tasks = _build_parallel_tasks(args, targets, document, original_cwd)

    def _record(index: int, result: BatchResult) -> None:
        nonlocal first_failure_code
        results[index] = result
        if not result.ok and first_failure_code is None:
            first_failure_code = result.code or EXIT_COMPILE_FAILED
        if result.output and (verbose or not result.ok):
            console.print(tail_output(result.output), markup=False, highlight=False)

    pool = None
    try:
        pool = BatchWorkerPool(jobs, logger)
    except Exception as exc:  # worker 启动失败：整批回退到原有一次性子进程
        logger.warning(_("批处理 worker 不可用，回退一次性子进程: %(e)s") % {"e": exc})

    if pool is not None:
        _drain_worker_pool(pool, tasks, _record, logger)

    # worker 池未启动、或极端情况下丢失结果：只对缺失项回退，避免重复编译。
    _fallback_missing(tasks, results, targets, jobs, original_cwd, _record, logger)
    return _parallel_records(targets, results), first_failure_code


def _serial_subproject(
    args,
    name: str,
    alias,
    document,
    original_cwd: Path,
    runner,
    logger,
) -> tuple[tuple, int | None]:
    """进程内编译一个子项目，返回汇总记录与该项目的失败码。"""
    # 子项目参数与并发路径共用同一份构造逻辑，保证两条路径旗标一致。
    sub_args = make_child_args(args, alias=alias, document=document)

    # 子项目条幅版式不变，配色沿用“1 次 X 编译”（running 黄粗线）；
    # 批次标题走 additional 蓝粗线，两者仅按颜色区分层级。
    print_message(
        _("子项目 · %(name)s") % {"name": name} if alias else name, "running"
    )

    failure_code: int | None = None
    with contextlib.chdir(original_cwd):
        started = time.perf_counter()
        ok = True
        error = ""
        # 批次子项目的逐条命令/警告摘要收拢进末尾三阶段面板，子流程自身的
        # 终端回显默认静默；-vb 详细模式恢复完整命令/逐轮回显便于排查。
        quiet = not bool(getattr(args, "verbose", False))
        with suppressed_output(quiet):
            try:
                runner(sub_args)
            except SystemExit as exc:
                code = int(exc.code or 0)
                ok = code == 0
                if not ok:
                    failure_code = code
            except Exception as exc:  # 子流程异常也继续编其余项目
                logger.exception(_("子项目 %(name)s 编译异常") % {"name": name})
                ok = False
                error = str(exc)
                failure_code = EXIT_COMPILE_FAILED
        elapsed = time.perf_counter() - started

        state = getattr(sub_args, "_batch_state", None)
        log_rel = None
        if not ok and state is not None and state.context.work_root and state.project.output_name:
            log = Path(state.project.auxdir) / f"{state.project.output_name}.log"
            path = state.context.work_root / log
            if path.is_file():
                log_rel = (
                    path.relative_to(original_cwd).as_posix()
                    if path.is_relative_to(original_cwd)
                    else path.as_posix()
                )
    return (name, ok, elapsed, error, log_rel), failure_code


def _run_serial_subprojects(args, targets, document, original_cwd: Path, runner, logger):
    records = []
    first_failure_code: int | None = None
    for name, alias in targets:
        record, code = _serial_subproject(
            args, name, alias, document, original_cwd, runner, logger
        )
        records.append(record)
        if first_failure_code is None and code is not None:
            first_failure_code = code
    return records, first_failure_code


def _print_batch_summary(records, started_batch: float) -> list[tuple]:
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
    return failed


def _print_batch_failures(failed: list[tuple]) -> None:
    category_header(_("失败"), f"{len(failed)}")
    for name, _ok, _elapsed, error, log_rel in failed:
        panel_kv(name, _("编译失败"), value_style="red")
        if log_rel:
            panel_kv(_("诊断日志"), log_rel, value_style="dim")
        if error:
            panel_kv(_("错误"), error, value_style="red")
    console.print()
    panel_rule("=", style="white")


def run_all_subprojects(args, cp, logger, *, runner, watch_runner=None) -> None:
    """``-ap/--all-subprojects``：逐个或并发编译子项目，任一失败不中断其余项目。"""

    original_cwd = Path.cwd()
    started_batch = time.perf_counter()
    targets, document = _batch_targets(args, cp, original_cwd)
    if not targets:
        logger.error(_("未找到主文件或子项目，无法批量编译"))
        exit_pytexmk(EXIT_ERROR)

    # -ap -w：监听根项目和全部子项目，只重编发生变化的项目。
    if getattr(args, "watch", False):

        watch_runner(
            args,
            targets,
            document,
            original_cwd,
            runner=runner,
            child_factory=make_child_args,
        )
        return

    jobs = max(1, int(getattr(args, "jobs", 1) or 1))
    if jobs > 1 and len(targets) > 1:
        records, first_failure_code = _run_parallel_subprojects(
            args, targets, document, original_cwd, logger
        )
    else:
        print_message(_("开始批量编译 · %(n)s 项") % {"n": len(targets)}, "additional")
        records, first_failure_code = _run_serial_subprojects(
            args, targets, document, original_cwd, runner, logger
        )

    failed = _print_batch_summary(records, started_batch)
    if failed:
        _print_batch_failures(failed)
    exit_pytexmk(first_failure_code or 0)

