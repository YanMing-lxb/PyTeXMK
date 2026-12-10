"""批量编译的子进程命令构造与执行。

``-ap --jobs N`` 不在父进程里直接调用 ``run_workflow``：每个子项目都需要独立的
``cwd``、控制台和 TeX 子进程环境。串行路径保持原来的进程内实现；并发路径使用
独立 Python/PyInstaller 进程，避免线程间争用全局工作目录。
"""

from __future__ import annotations

import copy
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from ..lifecycle import EXIT_COMPILE_FAILED, EXIT_ERROR

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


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


def build_child_command(args) -> list[str]:
    """把父 Namespace 转成子进程 argv，保留会影响编译结果的旗标。"""
    command = _interpreter_command()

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


def run_child(name: str, child_args, cwd: Path) -> BatchResult:
    """在独立进程中执行一个子项目，返回可汇总的结果。"""
    command = build_child_command(child_args)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except OSError as exc:
        return BatchResult(
            name=name,
            ok=False,
            elapsed=time.perf_counter() - started,
            code=EXIT_ERROR,
            error=str(exc),
        )

    code = completed.returncode
    if code < 0:
        code = EXIT_COMPILE_FAILED
    output = completed.stdout or ""
    ok = code == 0
    return BatchResult(
        name=name,
        ok=ok,
        elapsed=time.perf_counter() - started,
        code=code,
        output=output,
        error="" if ok else (last_error_line(output) or f"exit code {code}"),
    )
