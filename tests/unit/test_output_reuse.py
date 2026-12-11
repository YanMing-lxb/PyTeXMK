"""用例：产物复用的“一次校验”边界。

优化点是把 pypdf 解析（0.86 MB 论文 ≈ 117 ms，Linux 上还要先 import ≈ 118 ms）
换成一次 ``stat`` 的身份比对。这类“省掉校验”的优化最容易变成“省掉正确性”，
所以用例盯三件事：

  1. 身份一致时确实不再解析（缓存/记录都得兑现，否则等于没做）；
  2. 文件一改，身份立刻失效，必须重新解析；
  3. 记录格式升级后（旧状态文件没有 ``pdf_stat``）不能把好好的一份 PDF 判死。
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from pytexmk.core import delivery
from pytexmk.core.delivery import delivery_reuse
from pytexmk.core.shared.state import BuildState
from pytexmk.io import pdf as pdf_tools


def _write_pdf(path: Path, pages: int = 1) -> None:
    """写一个最小但可被 pypdf 解析的多页 PDF。"""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + index} 0 R" for index in range(pages))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>")
    for _ in range(pages):
        objects.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] >>")
    body = "%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{index} 0 obj\n{obj}\nendobj\n"
    xref_at = len(body)
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    body += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    body += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    )
    path.write_bytes(body.encode("latin-1"))


@pytest.fixture(autouse=True)
def _clear_cache():
    pdf_tools.clear_inspect_cache()
    yield
    pdf_tools.clear_inspect_cache()


def test_inspect_pdf_reuses_result_until_file_changes(tmp_path, monkeypatch):
    calls: list[str] = []
    original = pdf_tools._inspect_pdf_uncached

    def _counting(path, size):
        calls.append(str(path))
        return original(path, size)

    monkeypatch.setattr(pdf_tools, "_inspect_pdf_uncached", _counting)

    target = tmp_path / "main.pdf"
    _write_pdf(target, pages=3)
    first = pdf_tools.inspect_pdf(target)
    second = pdf_tools.inspect_pdf(target)
    assert first == second and first.pages == 3
    assert len(calls) == 1

    _write_pdf(target, pages=5)
    third = pdf_tools.inspect_pdf(target)
    assert third.pages == 5
    assert len(calls) == 2

    pdf_tools.clear_inspect_cache()
    pdf_tools.inspect_pdf(target)
    assert len(calls) == 3


def test_inspect_pdf_caches_failures_and_missing(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_text("not a pdf", encoding="utf-8")
    first = pdf_tools.inspect_pdf(broken)
    second = pdf_tools.inspect_pdf(broken)
    assert first == second and first.reason == "not-pdf"
    assert pdf_tools.inspect_pdf(tmp_path / "gone.pdf").reason == "missing"


def test_record_outputs_stores_identity_and_detects_replacement(tmp_path):
    pdf = tmp_path / "main.pdf"
    _write_pdf(pdf)
    state = BuildState(tmp_path, "main")
    assert state.record_outputs(pdf, None)

    record = state.output_record()
    assert record["pdf"].startswith("sha256:")
    assert record["pdf_stat"]["size"] == pdf.stat().st_size
    assert state.output_stat_matches("pdf", pdf)
    # 记录里还没有 synctex 身份（这次没传），不能冒充“一致”
    assert not state.output_stat_matches("synctex", pdf)

    _write_pdf(pdf, pages=2)
    assert not state.output_stat_matches("pdf", pdf)


def test_outputs_present_trusts_record_when_identity_matches(tmp_path, monkeypatch, make_plan):
    pdf = tmp_path / "main.pdf"
    _write_pdf(pdf, pages=4)
    state = BuildState(tmp_path, "main")
    state.record_outputs(pdf, None)

    calls: list[str] = []
    original = delivery_reuse.inspect_pdf

    monkeypatch.setattr(delivery_reuse, "inspect_pdf", lambda path: calls.append(str(path)) or original(path))
    scope = SimpleNamespace(outdir=str(tmp_path), output_name="main", synctex=False)
    plan = make_plan(scope)
    assert delivery.outputs_present(plan, state)
    assert calls == []

    # 文件被替换后必须回到真正的校验
    _write_pdf(pdf, pages=1)
    assert delivery.outputs_present(plan, state)
    assert calls == [str(pdf)]


def test_outputs_present_without_record_still_parses(tmp_path, monkeypatch, make_plan):
    """旧状态文件没有 ``pdf_stat``：必须回落到解析，不能靠“记录像是有”蒙混。"""
    pdf = tmp_path / "main.pdf"
    _write_pdf(pdf)
    calls: list[str] = []
    original = delivery_reuse.inspect_pdf

    monkeypatch.setattr(delivery_reuse, "inspect_pdf", lambda path: calls.append(str(path)) or original(path))
    scope = SimpleNamespace(outdir=str(tmp_path), output_name="main", synctex=False)
    assert delivery.outputs_present(make_plan(scope), BuildState(tmp_path, "main"))
    assert calls == [str(pdf)]


def test_outputs_match_record_skips_digest_when_identity_matches(tmp_path, make_plan):
    pdf = tmp_path / "main.pdf"
    _write_pdf(pdf)
    state = BuildState(tmp_path, "main")
    state.record_outputs(pdf, None)
    scope = SimpleNamespace(outdir=str(tmp_path), output_name="main", synctex=False)
    plan = make_plan(scope)
    assert delivery.outputs_match_record(plan, state)

    _write_pdf(pdf, pages=2)
    assert not delivery.outputs_match_record(plan, state)
