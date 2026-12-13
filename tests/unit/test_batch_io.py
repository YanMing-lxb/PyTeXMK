"""并发编译输出裁剪：ANSI/回车清理、超长截断与最后错误行。"""

from pytexmk.cli.batch_io import last_error_line, tail_output


def test_tail_output_strips_ansi_and_carriage_returns():
    assert tail_output("\x1b[31mboom\x1b[0m\r\nok") == "boom\nok"


def test_tail_output_keeps_short_output_untouched():
    assert tail_output("line 1\nline 2\n") == "line 1\nline 2"


def test_tail_output_truncates_from_the_front_with_a_marker():
    text = "x" * 40

    out = tail_output(text, limit=10)

    assert out.startswith("…（前文已截断）\n")
    assert out.endswith("x" * 10)
    assert len(out.splitlines()[-1]) == 10


def test_last_error_line_skips_trailing_blank_lines():
    assert last_error_line("first\n\n  fatal: missing file  \n\n") == "fatal: missing file"


def test_last_error_line_returns_empty_for_blank_output():
    assert last_error_line(" \n\t\n") == ""
