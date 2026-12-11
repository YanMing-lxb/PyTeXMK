"""批量编译子进程的参数与命令构造。"""

from __future__ import annotations

import copy
import sys
from dataclasses import dataclass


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
