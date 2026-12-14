"""INV-3 / INV-6：编译产物、增量跳过与报告产物的契约。

产物清单用"名字集合"而不是字节比对：PDF/SyncTeX 内容含时间戳与 UUID，
逐字节比对必然抖动；能表达契约的是**出现了哪些文件、PDF 有几页、报告有哪些键**。
"""

from __future__ import annotations

import json


def _listing(project) -> list[str]:
    rows: list[str] = []
    for folder in ("Build", "Auxiliary"):
        base = project / folder
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                rows.append(f"{folder}/{path.relative_to(base).as_posix()}")
    return rows


def test_compile_outputs_and_text(cli_engine, golden):
    result = cli_engine.run()
    assert result.code == 0, result.text[-2000:]

    golden("compile_success.txt", cli_engine.normalize(result.text))
    golden("compile_outputs.txt", "\n".join(_listing(cli_engine.project)) + "\n")

    pdf = cli_engine.project / "Build" / "main.pdf"
    assert pdf.exists()
    from pypdf import PdfReader

    assert len(PdfReader(str(pdf)).pages) == 1


def test_second_run_reuses_outputs(cli_engine, golden):
    """源文件未变时第二轮必须跳过编译，且不改写 PDF。"""
    assert cli_engine.run().code == 0
    pdf = cli_engine.project / "Build" / "main.pdf"
    stamp = pdf.stat().st_mtime_ns

    second = cli_engine.run()
    assert second.code == 0
    assert pdf.stat().st_mtime_ns == stamp, "源未变却重写了 PDF"
    golden("compile_reused.txt", cli_engine.normalize(second.text))


def test_report_files_after_success(cli_engine, golden):
    assert cli_engine.run().code == 0
    result = cli_engine.run("-r")
    assert result.code == 0, result.text[-2000:]

    payload = json.loads(
        (cli_engine.project / "Auxiliary" / "main.pytexlogs-report.json").read_text(encoding="utf-8")
    )
    golden("report_keys.json", json.dumps(sorted(payload.keys()), ensure_ascii=False, indent=2) + "\n")
    assert (cli_engine.project / "Auxiliary" / "main.pytexlogs-report.md").stat().st_size > 0
