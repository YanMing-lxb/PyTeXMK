"""批处理 worker 进程池与 --batch-worker 常驻子进程协议。"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from ..base.exit import EXIT_COMPILE_FAILED, EXIT_ERROR
from ..base.i18n import set_language
from .batch_command import BatchResult, build_child_command, interpreter_command
from .batch_io import capture_tail, last_error_line, tail_file

_ = set_language("cli_workflow")


def _worker_execute(task: dict) -> dict:
    """在 worker 进程内执行一个任务，stdout/stderr 写入任务日志。"""
    started = time.perf_counter()
    task_id = task.get("task_id")
    log_path = Path(task["log"])
    saved_stdout, saved_stderr = sys.stdout, sys.stderr
    code = EXIT_ERROR
    error = ""
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            sys.stdout = log
            sys.stderr = log
            try:
                from .cli_args import parse_args
                from .workflow import run_workflow

                os.chdir(task["cwd"])
                child_args = parse_args(list(task["argv"]))
                run_workflow(child_args)
                code = 0
            except SystemExit as exc:
                raw_code = exc.code
                code = int(raw_code) if isinstance(raw_code, int) else EXIT_ERROR
            except Exception as exc:
                error = str(exc)
                traceback.print_exc()
                code = EXIT_ERROR
    except OSError as exc:
        error = str(exc)
    finally:
        sys.stdout = saved_stdout
        sys.stderr = saved_stderr

    output = tail_file(log_path)
    if code != 0 and not error:
        error = last_error_line(output) or f"exit code {code}"
    return {
        "task_id": task_id,
        "ok": code == 0,
        "code": code,
        "elapsed": round(time.perf_counter() - started, 3),
        "error": error,
    }


def worker_main() -> None:
    """``--batch-worker`` 的协议循环；不对外暴露给普通用户。"""
    protocol = sys.stdout
    try:
        for line in sys.stdin:
            try:
                task = json.loads(line)
            except json.JSONDecodeError:
                continue
            if task.get("shutdown"):
                break
            result = _worker_execute(task)
            protocol.write(json.dumps(result, ensure_ascii=False) + "\n")
            protocol.flush()
    finally:
        try:
            protocol.flush()
        except OSError:
            pass


class _WorkerUnavailable(RuntimeError):
    """worker 进程在任务完成前退出或协议不可用。"""


class _BatchWorker:
    """一个长生命周期的批处理子进程；每次只处理一个任务。"""

    def __init__(self) -> None:
        command = [*interpreter_command(), "--batch-worker"]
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
        # stdout 管道也由父进程持有；不显式关闭会在解释器退出时留下
        # ResourceWarning。stderr 在 Popen 里已并入 STDOUT，通常为 None。
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass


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

    def _run_one(self, worker: _BatchWorker, task: dict) -> BatchResult:
        """执行单个任务；worker 异常或无响应时回退一次性子进程。"""
        try:
            data = worker.run(task)
        except Exception as exc:  # worker 崩溃/协议损坏：本任务回退
            if self._logger is not None:
                self._logger.warning(_("批处理 worker 失败，回退子进程: %(e)s") % {"e": exc})
            data = None
        try:
            if data is None:
                return run_child(task["name"], task["child"], Path(task["cwd"]))
            output = tail_file(Path(task["log"]))
            raw_code = data.get("code", EXIT_ERROR)
            code = int(raw_code) if raw_code is not None else EXIT_ERROR
            ok = bool(data.get("ok")) and code == 0
            error = str(data.get("error") or "")
            if not ok and not error:
                error = last_error_line(output) or f"exit code {code}"
            return BatchResult(
                name=task["name"],
                ok=ok,
                elapsed=float(data.get("elapsed", 0.0) or 0.0),
                code=code,
                output=output,
                error=error,
            )
        except Exception as exc:
            return BatchResult(
                name=task["name"],
                ok=False,
                elapsed=0.0,
                code=EXIT_ERROR,
                error=str(exc),
            )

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
                result_queue.put((int(task["index"]), self._run_one(worker, task)))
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
        code, output = capture_tail(command, str(cwd), env)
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
