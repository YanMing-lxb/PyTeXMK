"""日志行宽与发行版分流：判定准确、参数画像互斥。

TeX 默认在 79 列折断输出，深路径会断在字符中间，日志解析只能拿到半截路径，
编辑器跳转与 SARIF 定位随之失效。两套参数体系互不兼容：MiKTeX 认
``-max-print-line``，TeX Live / Web2C 认 kpathsea 的 ``-cnf-line``；误传未知
选项会让引擎直接报错退出。判定以“当前引擎实际来自哪个目录”为准，而不是只看
PATH 里有没有另一套的标记程序。
"""

import pytest

from pytexmk.core.engine import distribution
from pytexmk.core.engine.distribution import Distribution
from pytexmk.core.engine.runner import CompileLaTeX

MIKTEX_FLAG = "-max-print-line=10000"
TL_CNF_FLAG = "-cnf-line=max_print_line=100000"

_MIKTEX_PATH = r"C:\Program Files\MiKTeX\miktex\bin\x64\pdflatex.exe"
_TEXLIVE_PATH = r"C:\texlive\2026\bin\windows\xelatex.exe"


def _compiler(**kwargs) -> CompileLaTeX:
    kwargs.setdefault("shell_escape", False)
    kwargs.setdefault("native", False)
    return CompileLaTeX(
        "main", "XeLaTeX", [".pdf"], [".aux"], "./Build/", "./Auxiliary/", False, **kwargs
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("MIKTEX_HOME", raising=False)


def _patch_distribution(monkeypatch, dist: Distribution) -> None:
    monkeypatch.setattr(
        distribution, "detect_distribution", lambda program=None: dist
    )


def test_miktex_adds_print_line_override(monkeypatch):
    _patch_distribution(monkeypatch, Distribution.MIKTEX)
    command = _compiler()._latex_command()
    assert MIKTEX_FLAG in command
    assert TL_CNF_FLAG not in command
    assert command.index(MIKTEX_FLAG) < command.index("main.tex")


def test_texlive_uses_cnf_line_override(monkeypatch):
    _patch_distribution(monkeypatch, Distribution.TEXLIVE)
    command = _compiler()._latex_command()
    assert MIKTEX_FLAG not in command
    assert TL_CNF_FLAG in command
    assert command.index(TL_CNF_FLAG) < command.index("main.tex")


def test_flag_does_not_disturb_existing_options(monkeypatch):
    _patch_distribution(monkeypatch, Distribution.MIKTEX)
    command = _compiler(synctex=False, shell_escape=True)._latex_command()
    assert MIKTEX_FLAG in command
    assert "-recorder" in command
    assert "-shell-escape" in command
    assert "-synctex=1" not in command


# ---------------------------------------------------------------- 发行版探测


def test_detect_miktex_by_home(monkeypatch):
    monkeypatch.setenv("MIKTEX_HOME", r"C:\miktex")
    monkeypatch.setattr(distribution.shutil, "which", lambda name: None)
    assert distribution.detect_distribution("xelatex") is Distribution.MIKTEX


def test_detect_by_engine_path_miktex(monkeypatch):
    monkeypatch.setattr(
        distribution.shutil, "which", lambda name: _MIKTEX_PATH if name == "xelatex" else None
    )
    assert distribution.detect_distribution("xelatex") is Distribution.MIKTEX


def test_detect_by_engine_path_texlive(monkeypatch):
    monkeypatch.setattr(
        distribution.shutil, "which", lambda name: _TEXLIVE_PATH if name == "xelatex" else None
    )
    assert distribution.detect_distribution("xelatex") is Distribution.TEXLIVE


def test_detect_marker_fallback_when_engine_missing(monkeypatch):
    # 引擎不在 PATH：退回标记二进制兜底；标记命中才算 MiKTeX。
    monkeypatch.setattr(
        distribution.shutil,
        "which",
        lambda name: r"C:\bin\initexmf.exe" if name == "initexmf" else None,
    )
    assert distribution.detect_distribution("xelatex") is Distribution.MIKTEX


def test_detect_texlive_without_markers(monkeypatch):
    monkeypatch.setattr(distribution.shutil, "which", lambda name: None)
    assert distribution.detect_distribution("xelatex") is Distribution.TEXLIVE


def test_shell_escape_off_flag_matches_profile(monkeypatch):
    _patch_distribution(monkeypatch, Distribution.MIKTEX)
    assert distribution.shell_escape_off_flag() == "--disable-write18"
    _patch_distribution(monkeypatch, Distribution.TEXLIVE)
    assert distribution.shell_escape_off_flag() == "-no-shell-escape"
