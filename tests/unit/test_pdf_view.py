"""PDF 修复视图：三条状态分支与候选截断的终端文案。"""

from pathlib import Path

from pytexmk.base.console import console
from pytexmk.cli.output import RichOutput
from pytexmk.cli.pdf_view import repair
from pytexmk.io.pdf import PdfRepairResult


class _FakeOperation:
    """按预设结果应答，并交出候选清单（模拟照着 .fls recorder 回传）。"""

    def __init__(self, result: PdfRepairResult) -> None:
        self.result = result

    def pdf_repair(self, project, root_dir, excluded_folder, auxdir=None, targets=None, *, on_candidates=None):
        if on_candidates is not None:
            on_candidates(self.result.listing)
        return self.result


def _render(result: PdfRepairResult, root: Path) -> str:
    with console.capture() as cap:
        repair(
            _FakeOperation(result),
            "main",
            str(root),
            "excluded",
            output=RichOutput(),
        )
    return cap.get()


def test_no_recorder_lists_at_most_twenty_candidates(tmp_path):
    listing = [tmp_path / f"pdf_{index:02d}.pdf" for index in range(23)]

    out = _render(PdfRepairResult(status="no-recorder", listing=listing), tmp_path)

    assert "找到 PDF 文件数目: 23" in out
    assert "未找到可信的 .fls recorder" in out
    assert "其余 3 个候选未列出" in out
    assert "pdf_22.pdf" not in out


def test_none_status_says_nothing_was_referenced(tmp_path):
    out = _render(PdfRepairResult(status="none"), tmp_path)

    assert "当前路径下没有被引用的 PDF 文件" in out
    assert "修复完成" not in out


def test_ok_status_reports_repair_count(tmp_path):
    result = PdfRepairResult(status="ok", candidates=[tmp_path / "a.pdf", tmp_path / "b.pdf"], ok=True)

    out = _render(result, tmp_path)

    assert "PDF 修复完成" in out
    assert "修复文件" in out and "2 个" in out


def test_none_output_returns_result_without_printing(tmp_path):
    result = PdfRepairResult(status="none")

    with console.capture() as cap:
        returned = repair(_FakeOperation(result), "main", str(tmp_path), "excluded")

    assert returned is result
    assert cap.get() == ""
