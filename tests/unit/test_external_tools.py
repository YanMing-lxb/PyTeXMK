"""PythonTeX 自动调度：.pytxcode 探测、工作目录与后置 LaTeX 轮次。"""

import logging
from pathlib import Path

from pytexmk.core.engine.compilation_loop import run_pythontex_if_present
from pytexmk.core.engine.runner import CompileLaTeX
from pytexmk.core.shared.signals import BibEngine
from pytexmk.core.tools.external_tools import ExternalToolRunner


def _model(tmp_path: Path, *, native: bool = True) -> CompileLaTeX:
    aux = tmp_path / "Auxiliary"
    aux.mkdir()
    return CompileLaTeX(
        "main",
        "XeLaTeX",
        [],
        [],
        str(tmp_path / "Build"),
        str(aux),
        False,
        native=native,
    )


def test_pythontex_code_is_detected_in_auxdir(tmp_path):
    model = _model(tmp_path)
    code = Path(model.auxdir) / "main.pytxcode"
    code.write_text("", encoding="utf-8")

    assert model.has_pythontex_code() is True
    assert model._pythontex_code_path() == code


def test_compile_pythontex_runs_in_code_directory(tmp_path):
    model = _model(tmp_path)
    (Path(model.auxdir) / "main.pytxcode").write_text("", encoding="utf-8")
    calls = []

    def fake_run(command, out_files, aux_files, program_name, **kwargs):
        calls.append((command, program_name, kwargs))
        return True

    model.MSP.run_command = fake_run
    model.compile_pythontex()

    assert calls[0][0] == ["pythontex", "main"]
    assert calls[0][1] == "pythontex"
    assert calls[0][2]["cwd"] == Path(model.auxdir).resolve()


def _bib_runner(tmp_path: Path, *, native: bool = True) -> ExternalToolRunner:
    aux = tmp_path / ".aux"
    aux.mkdir()
    calls: list[tuple[list[str], dict]] = []

    class FakeMsp:
        def run_command(self, command, out_files, aux_files, program_name, **kwargs):
            calls.append((command, kwargs))
            return True

    runner = ExternalToolRunner(
        msp_getter=lambda: FakeMsp(),
        out_files=[],
        aux_files=[],
        non_quiet=False,
        native=native,
        auxdir=str(aux),
        outdir=str(tmp_path / ".build"),
        jobname="main",
        output=None,
        on_subprocess_failure=lambda *args, **kwargs: None,
        logger=logging.getLogger(__name__),
    )
    runner._calls = calls  # type: ignore[attr-defined]
    return runner


def test_compile_bibtex_relaxes_paranoid_openout(tmp_path):
    """bibtex 在 TL paranoid 模式下写不进隐藏 auxdir，需放开输出目录限制。"""
    runner = _bib_runner(tmp_path)
    runner.compile_bib(BibEngine.BIBTEX)

    aux = tmp_path / ".aux"
    assert runner._calls[0][0] == ["bibtex", str(aux / "main")]
    assert runner._calls[0][1]["extra_env"] == {"openout_any": "a"}


def test_compile_biber_keeps_input_output_dir(tmp_path):
    runner = _bib_runner(tmp_path)
    runner.compile_bib(BibEngine.BIBER)

    aux = tmp_path / ".aux"
    assert runner._calls[0][0] == [
        "biber",
        "-quiet",
        "--input-directory",
        str(aux),
        "--output-directory",
        str(aux),
        "main",
    ]
    assert runner._calls[0][1].get("extra_env") is None


def test_run_pythontex_then_recompiles(monkeypatch):
    events = []

    class FakeModel:
        def has_pythontex_code(self):
            return True

        def compile_pythontex(self):
            events.append("pythontex")

        def compile_tex(self):
            events.append("latex")

    runtime = {}
    assert run_pythontex_if_present(FakeModel(), runtime, "XeLaTeX") is True
    assert events == ["pythontex", "latex"]
    assert "pythontex" in runtime
    # timings 的键是稳定 slug（显示名在 time_print 里按语言翻译）
    assert "latex_after_pythontex" in runtime
