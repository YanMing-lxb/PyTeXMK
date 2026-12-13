"""编译失败出口的显式契约：core 不默认替调用方决定是否显示诊断。"""

import pytest

from pytexmk.base.errors import EXIT_COMPILE_FAILED, PyTeXMKError
from pytexmk.core.engine.runner import CompileLaTeX
from pytexmk.io.process import SubprocessFailedError


def _runner_without_init(reporter):
    runner = object.__new__(CompileLaTeX)
    runner.failure_reporter = reporter
    runner.jobname = "main"
    runner.auxdir = "."
    runner.project_name = "main"
    return runner


def test_failure_without_reporter_does_not_analyze():
    runner = _runner_without_init(None)

    with pytest.raises(PyTeXMKError) as caught:
        runner._on_subprocess_failure()

    assert caught.value.code == EXIT_COMPILE_FAILED


def test_failure_with_reporter_calls_it_once():
    calls = []

    def reporter(*args, **kwargs):
        calls.append((args, kwargs))

    runner = _runner_without_init(reporter)

    with pytest.raises(PyTeXMKError):
        runner._on_subprocess_failure()

    assert len(calls) == 1
    assert calls[0][0] == ("main", ".")
    assert calls[0][1]["root_file"] == "main.tex"


def test_external_failure_passes_step_and_captured_output(monkeypatch):
    calls = []

    def reporter(*args, **kwargs):
        calls.append((args, kwargs))

    runner = _runner_without_init(reporter)
    monkeypatch.setattr(runner, "_has_dedicated_log", lambda step: False)
    exc = SubprocessFailedError(
        command=["biber", "main"],
        exit_code=2,
        stdout="ERROR - Cannot find file demo.bib\n",
        stderr="",
    )

    with pytest.raises(PyTeXMKError):
        runner._on_subprocess_failure("biber", exc)

    kwargs = calls[0][1]
    assert kwargs["step_status"] == {"biber": "failed"}
    assert kwargs["captured_outputs"] == {"biber": "ERROR - Cannot find file demo.bib"}


def test_external_failure_with_dedicated_log_omits_captured_output(monkeypatch):
    calls = []

    def reporter(*args, **kwargs):
        calls.append((args, kwargs))

    runner = _runner_without_init(reporter)
    monkeypatch.setattr(runner, "_has_dedicated_log", lambda step: True)
    exc = SubprocessFailedError(
        command=["biber", "main"],
        exit_code=2,
        stdout="ERROR - Cannot find file demo.bib\n",
        stderr="",
    )

    with pytest.raises(PyTeXMKError):
        runner._on_subprocess_failure("biber", exc)

    kwargs = calls[0][1]
    assert kwargs["step_status"] == {"biber": "failed"}
    assert kwargs["captured_outputs"] is None


def test_external_failure_without_output_omits_captured_output(monkeypatch):
    """stdout/stderr 都为空时不要传空字符串，避免诊断把它当成一条空错误。"""
    calls = []

    def reporter(*args, **kwargs):
        calls.append((args, kwargs))

    runner = _runner_without_init(reporter)
    monkeypatch.setattr(runner, "_has_dedicated_log", lambda step: False)
    exc = SubprocessFailedError(
        command=["biber", "main"],
        exit_code=2,
        stdout="",
        stderr="",
    )

    with pytest.raises(PyTeXMKError):
        runner._on_subprocess_failure("biber", exc)

    assert calls[0][1]["captured_outputs"] is None


def test_external_failure_truncates_oversized_captured_output(monkeypatch):
    """超过上限的捕获输出只保留尾部，并加显式截断提示。"""
    from pytexmk.core.engine.runner import _MAX_CAPTURED_OUTPUT

    calls = []

    def reporter(*args, **kwargs):
        calls.append((args, kwargs))

    runner = _runner_without_init(reporter)
    monkeypatch.setattr(runner, "_has_dedicated_log", lambda step: False)
    oversized = "HEAD\n" + "x" * (_MAX_CAPTURED_OUTPUT + 100)
    exc = SubprocessFailedError(
        command=["biber", "main"],
        exit_code=2,
        stdout=oversized,
        stderr="",
    )

    with pytest.raises(PyTeXMKError):
        runner._on_subprocess_failure("biber", exc)

    captured = calls[0][1]["captured_outputs"]["biber"]
    assert captured.startswith("…（前文已截断）\n")
    assert len(captured) <= _MAX_CAPTURED_OUTPUT + len("…（前文已截断）\n")
    assert "HEAD" not in captured
