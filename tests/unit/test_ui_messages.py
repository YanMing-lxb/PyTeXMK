"""``ui_messages`` 的横幅与魔法注释表。

此前该模块没有任何直接用例：横幅在超长消息下会算出负 padding，魔法注释表
出错时静默返回 None，两条路径都没人验证。
"""
from io import StringIO

import pytest
from rich.console import Console

import pytexmk.ui_messages as ui_messages


@pytest.fixture
def captured(monkeypatch):
    buffer = StringIO()
    con = Console(file=buffer, width=400, force_terminal=False, color_system=None)
    monkeypatch.setattr(ui_messages, "console", con)
    return buffer


def test_plain_message_is_printed_as_is(captured):
    ui_messages.print_message("普通消息")
    assert "普通消息" in captured.getvalue()
    assert "|" not in captured.getvalue()


@pytest.mark.parametrize(
    "state", ["additional", "running", "success", "warning", "error", "unknown"]
)
def test_stateful_message_draws_banner(captured, state):
    ui_messages.print_message("编译中", state)
    out = captured.getvalue()
    assert "| 编译中 |" in out
    # 上下两条分隔线不能为空
    assert out.count("=") >= 2


def test_state_decor_chars_match_semantics(captured):
    # 阶段开始/进行中用白线 =；成功 ▓；警告 !；错误 ✕；未知兜底 =。
    expected = {
        "additional": "=",
        "running": "=",
        "success": "▓",
        "warning": "!",
        "error": "✕",
        "unknown": "=",
    }
    for state, char in expected.items():
        captured.seek(0)
        captured.truncate(0)
        ui_messages.print_message("编译中", state)
        assert char in captured.getvalue(), state


@pytest.mark.parametrize("state", ["additional", "running"])
def test_stage_banners_use_plain_rule_without_reverse_video(state):
    # 阶段横幅（additional / running）不再用红底白字，只靠分隔线取色。
    _, in_style, out_style, text_style = ui_messages._STATE_STYLES[state]
    for style in (in_style, out_style, text_style):
        assert "on white" not in style
    assert in_style == out_style


def test_overlong_message_does_not_produce_negative_padding(captured):
    message = "x" * 200
    ui_messages.print_message(message, "success")
    assert f"| {message} |" in captured.getvalue()


def test_magic_comment_table_has_all_entries():
    table = ui_messages.magic_comment_desc_table()
    assert table is not None
    assert len(table.columns) == 3
    assert len(table.rows) == 4

    buffer = StringIO()
    Console(file=buffer, width=120, force_terminal=False, color_system=None).print(table)
    rendered = buffer.getvalue()
    for key in ("!TEX program", "!TEX root", "!TEX outdir", "!TEX auxdir"):
        assert key in rendered


def test_magic_comment_table_error_is_reported_not_raised(monkeypatch):
    def boom(*args, **kwargs):
        raise ValueError("模拟表格构造失败")

    monkeypatch.setattr(ui_messages.Table, "add_row", boom)
    assert ui_messages.magic_comment_desc_table() is None
