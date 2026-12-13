"""RichOutput 的终端落地：消息、命令、多段行、分隔线与编译检测报告。"""

from pytexmk.base.console import console, total_len
from pytexmk.base.output import CompileReport
from pytexmk.cli.output import RichOutput


def _render(action) -> str:
    with console.capture() as cap:
        action(RichOutput())
    return cap.get()


def test_line_segments_and_panel_rows_render_plain_text():
    out = _render(
        lambda o: (
            o.line("纯文本一行"),
            o.segments([("找到 PDF 文件数目: ", "plain"), ("3", "bold cyan")]),
            o.panel_kv("修复文件", "2 个"),
        )
    )

    assert "纯文本一行" in out
    assert "找到 PDF 文件数目: 3" in out
    assert "修复文件" in out and "2 个" in out


def test_command_prints_prefix_with_first_row_then_remaining_rows():
    out = _render(lambda o: o.command("运行命令: ", ["latexmk -xelatex", "  -interaction=nonstopmode"]))

    assert "运行命令: latexmk -xelatex" in out
    assert "  -interaction=nonstopmode" in out


def test_stream_line_wraps_long_output_into_multiple_rows():
    text = "word " * 40
    out = _render(lambda o: o.stream_line(text))
    rendered = [line for line in out.splitlines() if line.strip()]

    assert len(rendered) >= 2
    assert "word" in rendered[0]


def test_message_renders_state_banner():
    out = _render(lambda o: o.message("PDF 修复完成", "success"))

    assert "PDF 修复完成" in out


def test_separator_prints_a_full_width_rule():
    out = _render(lambda o: o.separator())
    rule = out.strip()

    assert rule and set(rule) == {"-"}


def test_compile_report_converged_round_summarises_stable_dimensions():
    out = _render(
        lambda o: o.compile_report(
            CompileReport(
                round_index=1,
                next_extra_compilations=0,
                total_compilations=3,
                dims={"bib": 0, "idx": 0, "toc": 0, "aux": 0, "out": 0, "log": 0},
                max_extra=5,
                compiled_program="XeLaTeX",
            )
        )
    )

    assert "检测报告" in out and "第 1 轮" in out
    assert "文献检测" in out and "日志信号" in out
    assert "结论：" in out
    assert "无需额外执行 XeLaTeX 编译。" in out
    assert "本次累计编译总次数：3 次" in out


def test_compile_report_skips_dimensions_the_project_never_used():
    out = _render(
        lambda o: o.compile_report(
            CompileReport(
                round_index=2,
                next_extra_compilations=0,
                total_compilations=2,
                dims={"bib": -1, "idx": -1, "toc": 0, "aux": 0, "out": -1, "log": -1},
                max_extra=5,
                compiled_program="XeLaTeX",
            )
        )
    )

    assert "文献检测" not in out and "日志信号" not in out
    assert "目录变化" in out and "交叉引用" in out
    assert "无需额外执行 XeLaTeX 编译。" in out


def test_compile_report_reports_stop_reason_and_limit_annotation():
    out = _render(
        lambda o: o.compile_report(
            CompileReport(
                round_index=4,
                next_extra_compilations=0,
                total_compilations=6,
                dims={"bib": 1, "idx": 0, "toc": 0, "aux": 1, "out": 0, "log": 0},
                max_extra=3,
                compiled_program="XeLaTeX",
                reached_limit=True,
                stop_reason="fixed_point",
            )
        )
    )

    assert "不动点" in out
    assert "需额外进行" not in out
    assert "已达 3 次额外编译安全上限，停止调度。" in out


def test_compile_report_turns_reached_limit_into_limit_stop_when_no_reason():
    out = _render(
        lambda o: o.compile_report(
            CompileReport(
                round_index=3,
                next_extra_compilations=1,
                total_compilations=5,
                dims={"bib": 1, "idx": 0, "toc": 0, "aux": 0, "out": 0, "log": 0},
                max_extra=2,
                reached_limit=True,
            )
        )
    )

    assert "已达额外编译安全上限，停止调度。" in out
    assert "已达 2 次额外编译安全上限" not in out
    assert "本次累计编译总次数：5 次" in out


def test_compile_report_without_reason_announces_next_rounds():
    out = _render(
        lambda o: o.compile_report(
            CompileReport(
                round_index=1,
                next_extra_compilations=2,
                total_compilations=1,
                dims={"bib": 1, "idx": 1, "toc": 1, "aux": 1, "out": 1, "log": 1},
                max_extra=5,
                compiled_program="XeLaTeX",
            )
        )
    )

    assert "需额外进行 2 次 XeLaTeX 编译。" in out
    assert "本次累计编译总次数" not in out


def test_separator_width_matches_layout_constant():
    out = _render(lambda o: o.separator())

    assert len(out.strip()) == total_len
