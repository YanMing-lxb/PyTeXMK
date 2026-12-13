"""耗时统计展示：slug 显示名与时长表渲染（不修改调用方字典）。"""

import datetime
import time

from pytexmk.base.console import console
from pytexmk.cli.timing_view import display_name, time_print


def test_display_name_translates_fixed_steps_and_tools():
    assert display_name("detect_aux") == "检测辅助文件"
    assert display_name("repair_pdf") == "修复 PDF 文件"
    assert display_name("bib_bibtex") == "bibtex 编译"
    assert display_name("index_makeindex") == "makeindex 编译"


def test_display_name_numbers_extra_rounds_and_unknown_slugs():
    assert display_name("latex_2", "XeLaTeX") == "XeLaTeX 2nd"
    assert display_name("latex_after_pythontex", "XeLaTeX") == "XeLaTeX (pythontex 后)"
    assert display_name("custom_step") == "custom_step"


def test_time_print_renders_summary_table_without_touching_inputs():
    runtime = {"latex_1": 1.2, "bib_bibtex": 0.3, "bib_bibtex_2": 0.1}
    original = dict(runtime)
    start_time = datetime.datetime.now(tz=datetime.UTC) - datetime.timedelta(seconds=5)

    with console.capture() as cap:
        time_print(start_time, runtime, program="XeLaTeX", start_perf=time.perf_counter() - 5)

    out = cap.get()
    assert "PyTeXMK 运行时长统计表" in out
    assert "LaTeX 编译时长" in out and "Python 运行时长" in out
    assert "XeLaTeX 1st" in out
    assert "PyTeXMK 运行时长:" in out
    assert runtime == original
