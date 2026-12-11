"""日志行宽：MiKTeX 从源头放宽，TeX Live 不传未知参数。

TeX 默认在 79 列折断输出，深路径会断在字符中间，日志解析只能拿到半截路径，
编辑器跳转与 SARIF 定位随之失效。``-max-print-line`` 只有 MiKTeX 认，TeX Live
传了会直接报错退出，所以必须按发行版判定，而不是无条件追加。
"""

import pytest

from pytexmk.core.engine import latex_command
from pytexmk.core.engine.runner import CompileLaTeX, is_miktex, shell_escape_off_flag

FLAG = "-max-print-line=10000"


def _compiler(**kwargs) -> CompileLaTeX:
    kwargs.setdefault("shell_escape", False)
    kwargs.setdefault("native", False)
    return CompileLaTeX(
        "main", "XeLaTeX", [".pdf"], [".aux"], "./Build/", "./Auxiliary/", False, **kwargs
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("MIKTEX_HOME", raising=False)


def test_miktex_adds_print_line_override(monkeypatch):
    monkeypatch.setattr(latex_command, "is_miktex", lambda: True)
    command = _compiler()._latex_command()
    assert FLAG in command
    assert command.index(FLAG) < command.index("main.tex")


def test_texlive_does_not_pass_miktex_only_flag(monkeypatch):
    monkeypatch.setattr(latex_command, "is_miktex", lambda: False)
    assert FLAG not in _compiler()._latex_command()


def test_flag_does_not_disturb_existing_options(monkeypatch):
    monkeypatch.setattr(latex_command, "is_miktex", lambda: True)
    command = _compiler(synctex=False, shell_escape=True)._latex_command()
    assert FLAG in command
    assert "-recorder" in command
    assert "-shell-escape" in command
    assert "-synctex=1" not in command


def test_is_miktex_detects_home(monkeypatch):
    monkeypatch.setenv("MIKTEX_HOME", r"C:\miktex")
    monkeypatch.setattr(latex_command.shutil, "which", lambda name: None)
    assert is_miktex() is True


def test_is_miktex_detects_marker_binary(monkeypatch):
    monkeypatch.setattr(
        latex_command.shutil, "which", lambda name: r"C:\bin\x.exe" if name == "miktex-xetex" else None
    )
    assert is_miktex() is True


def test_is_miktex_false_without_markers(monkeypatch):
    monkeypatch.setattr(latex_command.shutil, "which", lambda name: None)
    assert is_miktex() is False


def test_shell_escape_off_flag_shares_detection(monkeypatch):
    """关闭 write18 与放宽行宽必须基于同一个发行版判定，避免两处漂移。"""
    monkeypatch.setattr(latex_command, "is_miktex", lambda: True)
    assert shell_escape_off_flag() == "--disable-write18"
    monkeypatch.setattr(latex_command, "is_miktex", lambda: False)
    assert shell_escape_off_flag() == "-no-shell-escape"
