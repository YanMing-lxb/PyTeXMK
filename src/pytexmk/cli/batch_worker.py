"""``--batch-worker`` 常驻子进程：只做参数解析与工作流执行，不参与父进程调度。"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

from ..base.exit import EXIT_ERROR
from .cli_batch import last_error_line, tail_file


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
