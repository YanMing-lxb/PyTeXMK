"""批量编译的子进程命令构造与执行。

``-ap --jobs N`` 不在父进程里直接调用 ``run_workflow``：每个子项目都需要独立的
``cwd``、控制台和 TeX 子进程环境。串行路径保持原来的进程内实现；并发路径使用
独立 Python/PyInstaller 进程，避免线程间争用全局工作目录。
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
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
from ..base.timing import pair_stats_table, print_elapsed
from ..core.subprojects import has_magic

_ = set_language("cli_workflow")

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TAIL_LIMIT = 16000


@dataclass
class BatchResult:
    """一个子项目的子进程执行结果。"""

    name: str
    ok: bool
    elapsed: float
    code: int
    output: str = ""
    error: str = ""


def make_child_args(args, *, alias: str | None, document: str | None):
    """复制父参数，构造一个不继承 -ap/-w 的子流程参数对象。"""
    child = copy.copy(args)
    child.subproject = alias
    child.all_subprojects = False
    child.watch = False
    child._batch_child = True
    child._batch_state = None
    child.document = document if alias is None else None
    child.jobs = 1
    return child


def _interpreter_command() -> list[str]:
    # 源码运行走 -m；PyInstaller 冻结后 sys.executable 本身就是启动器。
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "pytexmk"]


def build_child_argv(args) -> list[str]:
    """把父 Namespace 转成子进程参数；返回不含解释器的 argv。"""
    command: list[str] = []

    if getattr(args, "pdflatex", False):
        command.append("-p")
    elif getattr(args, "xelatex", False):
        command.append("-x")
    elif getattr(args, "lualatex", False):
        command.append("-l")

    if getattr(args, "draft", False):
        command.append("-d")
    if getattr(args, "non_quiet", False):
        command.append("-nq")
    if getattr(args, "verbose", False):
        command.append("-vb")
    if getattr(args, "force_rebuild", False):
        command.append("-f")

    if getattr(args, "clean", False):
        command.append("-c")
    elif getattr(args, "clean_out", False):
        command.append("-C")
    elif getattr(args, "clean_recursive", False):
        command.append("-ca")
    elif getattr(args, "clean_recursive_out", False):
        command.append("-Ca")

    for extra in getattr(args, "extra_args", None) or []:
        command.append(f"-pa={extra}")

    if getattr(args, "submission_pack", False):
        command.append("-sp")
        preset = getattr(args, "submission_preset", None)
        if preset:
            command.append(preset)

    # 内部标记：子流程不再打印版本横幅；也避免被误认为普通公开参数。
    command.append("--batch-child")
    if args.subproject:
        command.extend(["-s", args.subproject])
    elif args.document:
        command.append(args.document)
    return command


def build_child_command(args) -> list[str]:
    """构造完整的子进程命令（解释器 + 参数）。"""
    return [*_interpreter_command(), *build_child_argv(args)]


def _clean_output(text: str) -> str:
    return _ANSI_RE.sub("", text or "").replace("\r\n", "\n").replace("\r", "\n")


def tail_output(text: str, limit: int = 16000) -> str:
    """限制并发子进程回显长度，避免一次失败刷满终端。"""
    cleaned = _clean_output(text).rstrip()
    if len(cleaned) <= limit:
        return cleaned
    return "…（前文已截断）\n" + cleaned[-limit:]


def last_error_line(output: str) -> str:
    for line in reversed(_clean_output(output).splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


class _TailBuffer:
    """只保留最后 ``limit`` 个字符，避免并发批次把完整日志留在内存。

    读取线程按块追加；每块进入后立即裁掉头部超出上限的部分。这样即使单个
    子项目输出几十 MB，父进程的驻留字符串也不会超过上限（忽略最后一个块的
    临时大小）。
    """

    def __init__(self, limit: int = _TAIL_LIMIT) -> None:
        self._chunks: deque[str] = deque()
        self._size = 0
        self._limit = limit

    def append(self, text: str) -> None:
        if not text:
            return
        self._chunks.append(text)
        self._size += len(text)
        while self._size > self._limit and len(self._chunks) > 1:
            removed = self._chunks.popleft()
            self._size -= len(removed)
        if self._size > self._limit and self._chunks:
            self._chunks[0] = self._chunks[0][-self._limit :]
            self._size = self._limit

    def text(self) -> str:
        return "".join(self._chunks)


def _capture_tail(
    command: list[str],
    cwd: str,
    env: dict[str, str],
    *,
    limit: int = _TAIL_LIMIT,
) -> tuple[int, str]:
    """启动子进程并只保留 stdout 尾部；返回 ``(returncode, tail)``。"""
    process = subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    tail = _TailBuffer(limit)

    def _drain() -> None:
        stream = process.stdout
        if stream is None:
            return
        while True:
            chunk = stream.read(4096)
            if not chunk:
                return
            tail.append(chunk)

    reader = threading.Thread(target=_drain, name="pytexmk-batch-tail", daemon=True)
    reader.start()
    try:
        code = process.wait()
    except KeyboardInterrupt:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise
    finally:
        reader.join()
    return code, tail.text()


def tail_file(path: Path, limit: int = _TAIL_LIMIT) -> str:
    """从日志文件尾部读取最多 ``limit`` 个 UTF-8 字节。"""
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - limit))
            data = stream.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return text[-limit:]


class _WorkerUnavailable(RuntimeError):
    """worker 进程在任务完成前退出或协议不可用。"""


class _BatchWorker:
    """一个长生命周期的批处理子进程；每次只处理一个任务。"""

    def __init__(self) -> None:
        command = [*_interpreter_command(), "--batch-worker"]
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=os.environ.copy(),
        )

    def run(self, task: dict) -> dict:
        if self.process.poll() is not None:
            raise _WorkerUnavailable("batch worker exited before task")
        stdin = self.process.stdin
        stdout = self.process.stdout
        if stdin is None or stdout is None:
            raise _WorkerUnavailable("batch worker has no pipe")

        try:
            payload = {
                key: task[key]
                for key in ("task_id", "cwd", "argv", "log")
                if key in task
            }
            stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise _WorkerUnavailable("batch worker pipe closed") from exc

        while True:
            line = stdout.readline()
            if not line:
                raise _WorkerUnavailable("batch worker exited without result")
            try:
                result = json.loads(line)
            except json.JSONDecodeError:
                # 启动期诊断或第三方输出；协议只认带 task_id 的 JSON 行。
                continue
            if result.get("task_id") == task.get("task_id"):
                return result

    def close(self) -> None:
        process = self.process
        if process.poll() is None:
            try:
                if process.stdin is not None:
                    process.stdin.write('{"shutdown": true}\n')
                    process.stdin.flush()
                    process.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


class BatchWorkerPool:
    """固定数量的批处理 worker，任务失败时回退到一次性子进程。"""

    def __init__(self, jobs: int, logger=None) -> None:
        self._logger = logger
        self._tempdir = tempfile.TemporaryDirectory(prefix="pytexmk-batch-worker-")
        self._workers: list[_BatchWorker] = []
        self._closed = False
        try:
            for _ in range(jobs):
                self._workers.append(_BatchWorker())
        except Exception:
            for worker in self._workers:
                worker.close()
            self._tempdir.cleanup()
            raise

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for worker in self._workers:
            worker.close()
        self._tempdir.cleanup()

    def iter_results(self, tasks: list[dict]):
        """按完成顺序产出 ``(index, BatchResult)``；结果不保证原顺序。"""
        task_queue: queue.Queue[dict] = queue.Queue()
        result_queue: queue.Queue[tuple[int, BatchResult]] = queue.Queue()
        for task in tasks:
            task_queue.put(task)

        def _run_worker(worker: _BatchWorker) -> None:
            while True:
                try:
                    task = task_queue.get_nowait()
                except queue.Empty:
                    return
                try:
                    data = worker.run(task)
                except Exception as exc:  # worker 崩溃/协议损坏：本任务回退
                    if self._logger is not None:
                        self._logger.warning("批处理 worker 失败，回退子进程: %s", exc)
                    data = None
                try:
                    if data is None:
                        result = run_child(task["name"], task["child"], Path(task["cwd"]))
                    else:
                        output = tail_file(Path(task["log"]))
                        raw_code = data.get("code", EXIT_ERROR)
                        code = int(raw_code) if raw_code is not None else EXIT_ERROR
                        ok = bool(data.get("ok")) and code == 0
                        error = str(data.get("error") or "")
                        if not ok and not error:
                            error = last_error_line(output) or f"exit code {code}"
                        result = BatchResult(
                            name=task["name"],
                            ok=ok,
                            elapsed=float(data.get("elapsed", 0.0) or 0.0),
                            code=code,
                            output=output,
                            error=error,
                        )
                except Exception as exc:
                    result = BatchResult(
                        name=task["name"],
                        ok=False,
                        elapsed=0.0,
                        code=EXIT_ERROR,
                        error=str(exc),
                    )
                result_queue.put((int(task["index"]), result))
                task_queue.task_done()

        threads = [
            threading.Thread(
                target=_run_worker,
                args=(worker,),
                name=f"pytexmk-batch-worker-{index}",
                daemon=True,
            )
            for index, worker in enumerate(self._workers)
        ]
        for thread in threads:
            thread.start()
        try:
            for _ in range(len(tasks)):
                yield result_queue.get()
        finally:
            for thread in threads:
                thread.join()
            self.close()

    def task_log_path(self, index: int) -> Path:
        return Path(self._tempdir.name) / f"task-{index}.log"


def run_child(name: str, child_args, cwd: Path) -> BatchResult:
    """在独立进程中执行一个子项目，返回可汇总的结果。"""
    command = build_child_command(child_args)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    started = time.perf_counter()
    try:
        code, output = _capture_tail(command, str(cwd), env)
    except OSError as exc:
        return BatchResult(
            name=name,
            ok=False,
            elapsed=time.perf_counter() - started,
            code=EXIT_ERROR,
            error=str(exc),
        )

    if code < 0:
        code = EXIT_COMPILE_FAILED
    ok = code == 0
    return BatchResult(
        name=name,
        ok=ok,
        elapsed=time.perf_counter() - started,
        code=code,
        output=output,
        error="" if ok else (last_error_line(output) or f"exit code {code}"),
    )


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
            _record(task["index"], run_child(task["name"], task["child"], original_cwd))
        else:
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
                        logger.exception("子项目 %s 回退执行异常", name)
                        result = BatchResult(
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
            result = BatchResult(
                name=name,
                ok=False,
                elapsed=0.0,
                code=EXIT_ERROR,
                error=_("未收到子进程结果"),
            )
        records.append((name, result.ok, result.elapsed, result.error, None))
    return records, first_failure_code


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
        records = []
        first_failure_code = None

        for name, alias in targets:
            # 子项目参数与并发路径共用同一份构造逻辑，保证两条路径旗标一致。
            sub_args = make_child_args(args, alias=alias, document=document)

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
                        runner(sub_args)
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
