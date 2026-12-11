"""编译失败出口的显式契约：core 不默认替调用方决定是否显示诊断。"""

import pytest

from pytexmk.base.errors import EXIT_COMPILE_FAILED, PyTeXMKError
from pytexmk.core.engine.runner import CompileLaTeX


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
