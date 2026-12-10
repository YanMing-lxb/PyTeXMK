"""INV-1 / INV-5 / INV-10：命令行参数面与只读输出的契约。

这里钉的是"用户看到的东西"：帮助页全文、参数默认值、版本行、``-e`` 与
``--show-config`` 的输出。任何一项变化都必须先被显式承认（重生成 golden），
不允许在重构中静默漂移。
"""

from __future__ import annotations

import json
import re


def test_help_text_is_stable(cli, golden):
    result = cli.run("-h")
    assert result.code == 0
    assert result.err.strip() == ""
    golden("help.txt", cli.normalize(result.out))


def test_version_line_format(cli, golden):
    result = cli.run("-v")
    assert result.code == 0
    assert re.fullmatch(r"PyTeXMK \d+\.\d+\.\d+\s*", result.out), result.out
    golden("version.txt", cli.normalize(result.out))


def test_parser_defaults_are_stable(tmp_path, golden):
    """``parse_args([])`` 的字段与默认值是 CLI 契约的一部分。"""
    from pytexmk.cli.cli_args import parse_args

    args = parse_args([])
    payload = {
        key: value
        for key, value in sorted(vars(args).items())
        if not key.startswith("_")
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str)
    golden("default_args.json", rendered + "\n")


def test_explain_output_is_stable(cli, golden):
    result = cli.run("-e")
    assert result.code == 0
    golden("explain.txt", cli.normalize(result.text))


def test_show_config_output_is_stable(cli, golden):
    result = cli.run("-sc")
    assert result.code == 0
    golden("show_config.txt", cli.normalize(result.text))


def test_unknown_option_exits_2(cli, golden):
    """已移除的选项必须继续按"未知参数"退出 2。"""
    result = cli.run("--synctex")
    assert result.code == 2
    golden("unknown_option.txt", cli.normalize(result.text))


def test_public_import_surface():
    """INV-10：包级惰性导出（``from pytexmk import ...``）必须仍然可用。

    注意 ``import pytexmk.cli_args`` 走的是模块查找，命中不了 ``__getattr__``，
    从来就不是受支持的写法；契约是属性访问这一条路径。
    """
    import pytexmk
    from pytexmk import cli_args, cli_workflow

    assert callable(pytexmk.main)
    assert hasattr(cli_args, "parse_args")
    assert hasattr(cli_workflow, "run_workflow")
