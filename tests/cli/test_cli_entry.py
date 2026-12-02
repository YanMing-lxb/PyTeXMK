"""CLI 启动器：`--version` 快速路径必须只输出一行版本号。"""

import sys
from types import SimpleNamespace

import pytest

from pytexmk._launcher import main
from pytexmk.version import __version__, script_name


def _run_version(monkeypatch, capsys, flag: str) -> str:
    monkeypatch.setattr(sys, "argv", ["pytexmk", flag])
    main()
    return capsys.readouterr().out


def test_version_fast_path_long_flag(monkeypatch, capsys):
    assert _run_version(monkeypatch, capsys, "--version") == f"{script_name} {__version__}\n"


def test_version_fast_path_short_flag(monkeypatch, capsys):
    assert _run_version(monkeypatch, capsys, "-v") == f"{script_name} {__version__}\n"


def test_keyboard_interrupt_exits_130(monkeypatch, capsys):
    """Ctrl+C 中断走标准 SIGINT 退出码 130，并打印中断提示。"""
    import pytexmk.cli.cli_args as cli_args
    import pytexmk.cli.cli_workflow as cli_workflow
    from pytexmk.cli import __main__ as cli_main

    monkeypatch.setattr(cli_args, "parse_args", lambda: SimpleNamespace())

    def _raise(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_workflow, "run_workflow", _raise)

    with pytest.raises(SystemExit) as exc:
        cli_main.main()
    assert exc.value.code == 130
    captured = capsys.readouterr()
    assert "PyTeXMK 已被用户中断" in captured.out + captured.err
