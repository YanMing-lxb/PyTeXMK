"""``-ap --jobs`` 子进程命令构造契约。

并发路径不能把父进程的 ``-ap/-w/--jobs`` 带进子进程，否则子项目会再次
展开批次或进入 watch；同时必须保留引擎、草稿、清理、额外参数等影响结果的
旗标。这里直接断言 argv，不启动真实 TeX。
"""

import sys
from types import SimpleNamespace

from pytexmk.cli import cli_batch


def _args(**overrides):
    values = {
        "pdflatex": False,
        "xelatex": True,
        "lualatex": False,
        "draft": False,
        "non_quiet": False,
        "verbose": False,
        "force_rebuild": False,
        "clean": False,
        "clean_out": False,
        "clean_recursive": False,
        "clean_recursive_out": False,
        "extra_args": None,
        "submission_pack": False,
        "submission_preset": None,
        "subproject": None,
        "document": None,
        "all_subprojects": True,
        "watch": True,
        "jobs": 4,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_child_command_uses_subproject_and_drops_batch_flags():
    child = cli_batch.make_child_args(_args(), alias="chap1", document="root")
    command = cli_batch.build_child_command(child)

    assert command[:3] == [sys.executable, "-m", "pytexmk"]
    assert "-x" in command
    assert "-s" in command
    assert command[command.index("-s") + 1] == "chap1"
    assert "--batch-child" in command
    assert "-ap" not in command
    assert "-w" not in command
    assert "--jobs" not in command
    assert "root" not in command


def test_child_command_root_target_keeps_document():
    child = cli_batch.make_child_args(_args(), alias=None, document="main")
    command = cli_batch.build_child_command(child)

    assert "-s" not in command
    assert command[-1] == "main"
    assert "--batch-child" in command


def test_child_command_preserves_build_flags():
    child = cli_batch.make_child_args(
        _args(
            draft=True,
            non_quiet=True,
            verbose=True,
            force_rebuild=True,
            clean_out=True,
            extra_args=["-8bit"],
            submission_pack=True,
            submission_preset="em",
        ),
        alias="one",
        document=None,
    )
    command = cli_batch.build_child_command(child)

    for flag in ("-d", "-nq", "-vb", "-f", "-C", "-pa=-8bit", "-sp", "em"):
        assert flag in command
    assert command.index("-sp") + 1 == command.index("em")


def test_frozen_executable_does_not_use_module_flag(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    command = cli_batch.build_child_command(cli_batch.make_child_args(_args(), alias=None, document=None))
    assert command[:2] == [sys.executable, "-x"]
    assert "-m" not in command
    assert command[-1] == "--batch-child"
