"""运行时长统计口径：重复工具累加与明细键。"""

from pytexmk.cli import timing_view
from pytexmk.core.engine import _accumulate_tool_time  # noqa: PLC2701


def test_repeated_tool_time_is_accumulated_not_overwritten():
    runtime: dict[str, float] = {}
    _accumulate_tool_time(runtime, "bib", "bibtex", 0.3076, 1)
    _accumulate_tool_time(runtime, "bib", "bibtex", 0.3078, 2)

    assert runtime["bib_bibtex"] == 0.6154
    assert runtime["bib_bibtex_1"] == 0.3076
    assert runtime["bib_bibtex_2"] == 0.3078


def test_detail_keys_do_not_double_count_latex_seconds():
    assert timing_view._is_latex_slug("bib_bibtex") is True  # noqa: SLF001
    assert timing_view._is_latex_slug("bib_bibtex_1") is False  # noqa: SLF001
    assert timing_view._is_latex_slug("index_makeindex_2") is False  # noqa: SLF001
