"""``-ap --jobs`` 子进程命令构造契约。

并发路径不能把父进程的 ``-ap/-w/--jobs`` 带进子进程，否则子项目会再次
展开批次或进入 watch；同时必须保留引擎、草稿、清理、额外参数等影响结果的
旗标。这里直接断言 argv，不启动真实 TeX。
"""

import os
import sys
from types import SimpleNamespace

from pytexmk.cli import batch_command, batch_io, batch_worker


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
    child = batch_command.make_child_args(_args(), alias="chap1", document="root")
    command = batch_command.build_child_command(child)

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
    child = batch_command.make_child_args(_args(), alias=None, document="main")
    command = batch_command.build_child_command(child)

    assert "-s" not in command
    assert command[-1] == "main"
    assert "--batch-child" in command


def test_child_command_preserves_build_flags():
    child = batch_command.make_child_args(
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
    command = batch_command.build_child_command(child)

    for flag in ("-d", "-nq", "-vb", "-f", "-C", "-pa=-8bit", "-sp", "em"):
        assert flag in command
    assert command.index("-sp") + 1 == command.index("em")


def test_frozen_executable_does_not_use_module_flag(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    command = batch_command.build_child_command(batch_command.make_child_args(_args(), alias=None, document=None))
    assert command[:2] == [sys.executable, "-x"]
    assert "-m" not in command
    assert command[-1] == "--batch-child"


def _emitter(script: str) -> list[str]:
    return [sys.executable, "-c", script]


def testcapture_tail_keeps_only_suffix(tmp_path):
    script = "print('START-MARKER'); print('A' * 5000); print('ERROR: last line')"
    code, output = batch_worker.capture_tail(
        _emitter(script),
        str(tmp_path),
        os.environ.copy(),
        limit=120,
    )

    assert code == 0
    assert len(output) <= 120
    assert "START-MARKER" not in output
    assert "ERROR: last line" in output


def testcapture_tail_preserves_nonzero_exit(tmp_path):
    code, output = batch_worker.capture_tail(
        _emitter("print('ERROR: boom'); raise SystemExit(3)"),
        str(tmp_path),
        os.environ.copy(),
    )

    assert code == 3
    assert batch_worker.last_error_line(output) == "ERROR: boom"


def test_run_child_returns_tail_not_full_output(tmp_path, monkeypatch):
    script = "print('HEAD' * 5000); print('ERROR: tail only'); raise SystemExit(2)"
    monkeypatch.setattr(batch_worker, "build_child_command", lambda _args: _emitter(script))

    result = batch_worker.run_child("one", SimpleNamespace(), tmp_path)

    assert result.ok is False
    assert len(result.output) <= batch_io._TAIL_LIMIT
    assert "ERROR: tail only" in result.output
    assert result.error == "ERROR: tail only"


def test_worker_pool_reuses_one_worker_for_multiple_clean_tasks(tmp_path):
    root_tex = tmp_path / "main.tex"
    root_tex.write_text("\\documentclass{article}\n", encoding="utf-8")
    sub = tmp_path / "sub-a"
    sub.mkdir()
    (sub / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")

    pool = batch_worker.BatchWorkerPool(1, None)
    try:
        tasks = [
            {
                "index": 0,
                "task_id": 0,
                "name": "root",
                "child": SimpleNamespace(subproject=None),
                "cwd": str(tmp_path),
                "argv": ["-x", "-c", "--batch-child"],
                "log": str(pool.task_log_path(0)),
            },
            {
                "index": 1,
                "task_id": 1,
                "name": "sub-a",
                "child": SimpleNamespace(subproject="sub-a"),
                "cwd": str(tmp_path),
                "argv": ["-x", "-c", "--batch-child", "-s", "sub-a"],
                "log": str(pool.task_log_path(1)),
            },
        ]
        results = list(pool.iter_results(tasks))
    finally:
        pool.close()

    assert len(results) == 2
    assert all(result.ok for _index, result in results)
    assert {result.name for _index, result in results} == {"root", "sub-a"}


def test_worker_pool_preserves_subproject_not_found_code(tmp_path):
    (tmp_path / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    pool = batch_worker.BatchWorkerPool(1, None)
    try:
        task = {
            "index": 0,
            "task_id": 0,
            "name": "missing",
            "child": SimpleNamespace(subproject="missing"),
            "cwd": str(tmp_path),
            "argv": ["-x", "-c", "--batch-child", "-s", "missing"],
            "log": str(pool.task_log_path(0)),
        }
        result = list(pool.iter_results([task]))[0][1]
    finally:
        pool.close()

    assert result.ok is False
    assert result.code == 3


def test_worker_pool_falls_back_when_worker_raises(tmp_path, monkeypatch):
    (tmp_path / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    calls: list[str] = []

    def fake_run_child(name, _child, _cwd):
        calls.append(name)
        return batch_command.BatchResult(name=name, ok=True, elapsed=0.01, code=0)

    class Logger:
        def warning(self, *_args):
            pass

    monkeypatch.setattr(
        batch_worker._BatchWorker,
        "run",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("worker died")),
    )
    monkeypatch.setattr(batch_worker, "run_child", fake_run_child)

    pool = batch_worker.BatchWorkerPool(1, Logger())
    try:
        task = {
            "index": 0,
            "task_id": 0,
            "name": "root",
            "child": SimpleNamespace(subproject=None),
            "cwd": str(tmp_path),
            "argv": ["-x", "-c", "--batch-child"],
            "log": str(pool.task_log_path(0)),
        }
        result = list(pool.iter_results([task]))[0][1]
    finally:
        pool.close()

    assert result.ok is True
    assert calls == ["root"]


def test_worker_pool_keeps_serving_after_worker_dies(tmp_path, monkeypatch):
    """worker 死掉后，同一批次里的后续任务都要继续走一次性子进程，不能卡死。"""
    (tmp_path / "main.tex").write_text("\\documentclass{article}\n", encoding="utf-8")
    calls: list[str] = []

    def fake_run_child(name, _child, _cwd):
        calls.append(name)
        return batch_command.BatchResult(name=name, ok=True, elapsed=0.01, code=0)

    class Logger:
        def warning(self, *_args):
            pass

    monkeypatch.setattr(
        batch_worker._BatchWorker,
        "run",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("worker died")),
    )
    monkeypatch.setattr(batch_worker, "run_child", fake_run_child)

    pool = batch_worker.BatchWorkerPool(1, Logger())
    try:
        tasks = [
            {
                "index": index,
                "task_id": index,
                "name": name,
                "child": SimpleNamespace(subproject=None),
                "cwd": str(tmp_path),
                "argv": ["-x", "-c", "--batch-child"],
                "log": str(pool.task_log_path(index)),
            }
            for index, name in enumerate(("root", "sub-a", "sub-b"))
        ]
        results = list(pool.iter_results(tasks))
    finally:
        pool.close()

    assert len(results) == 3
    assert all(result.ok for _index, result in results)
    assert calls == ["root", "sub-a", "sub-b"]
