"""归档/复用回归测试：同目录搬运、产物存在性、辅助后缀。

``pytexmk.synctex`` 模块已在 1.3.0 移除；本文件保留的是与 SyncTeX **产物文件**
相关的归档/清理规则，和连通性自检无关（文件名原为 ``test_synctex.py``，
2026-12-14 按实际覆盖面更名）。
"""

import os
import re
import types
from pathlib import Path

from pytexmk.core import delivery
from pytexmk.io.file_ops import FileMoveRemoveManager


def test_move_specific_files_same_dir_keeps_files(tmp_path):
    """outdir == auxdir 时绝不能“先删目标再搬源”把产物删掉。"""
    (tmp_path / "main.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "main.synctex.gz").write_bytes(b"fake")

    moved = FileMoveRemoveManager().move_specific_files(
        ["main.pdf", "main.synctex.gz"], str(tmp_path), str(tmp_path)
    )

    assert moved == 0
    assert (tmp_path / "main.pdf").read_bytes() == b"%PDF-1.4"
    assert (tmp_path / "main.synctex.gz").exists()


def test_same_directory_detection(tmp_path):
    twin = tmp_path / "sub"
    twin.mkdir()
    assert delivery.same_directory(tmp_path, str(tmp_path) + os.sep)
    assert not delivery.same_directory(tmp_path, twin)


def _write_valid_pdf(path: Path) -> None:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    with path.open("wb") as handle:
        writer.write(handle)


def test_outputs_present_requires_synctex(tmp_path, make_plan):
    """只查 PDF 会让“被删掉 synctex”的工程永远跳过编译、永远跳不了转。"""
    state = types.SimpleNamespace(outdir=str(tmp_path), output_name="main")
    plan = make_plan(state)
    assert not delivery.outputs_present(plan)

    _write_valid_pdf(tmp_path / "main.pdf")
    assert not delivery.outputs_present(plan)

    (tmp_path / "main.synctex.gz").write_bytes(b"fake")
    assert delivery.outputs_present(plan)

    (tmp_path / "main.synctex.gz").unlink()
    (tmp_path / "main.synctex").write_bytes(b"fake")
    assert delivery.outputs_present(plan)


def test_aux_suffixes_do_not_glob_gz():
    """辅助后缀里不能再有裸 .gz，否则 -ca 会删掉用户自己的 *.gz 数据文件。"""
    from pytexmk.cli.state import SUFFIXES_AUX, SUFFIXES_OUT

    assert ".gz" not in SUFFIXES_AUX
    assert ".synctex.gz" in SUFFIXES_OUT


def test_aux_regex_escapes_inner_dots():
    """后缀里的点必须整体转义，不能把用户文件 x.runXxml 当成 main.run.xml。"""
    import argparse
    import logging

    from pytexmk.cli.state import RunContext, WorkflowState

    state = WorkflowState(context=RunContext(args=argparse.Namespace(), logger=logging.getLogger()))
    state.project.output_name = "main"
    state.project.refresh_file_lists()
    patterns = [re.compile(pattern) for pattern in state.project.aux_regex_files]
    assert not any(pattern.match("x.runXxml") for pattern in patterns)
    assert any(pattern.match("main.run.xml") for pattern in patterns)
