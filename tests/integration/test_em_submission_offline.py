"""EM 投稿包离线集成夹具：不依赖本机 TeX 工具链。

真实 CLI 端到端回归见 ``test_em_submission_cli.py``（缺 pdflatex/bibtex 时整段
跳过）。本文件在临时目录手工构造一份预写 ``.fls/.aux/.log`` 与占位图像/PDF
的最小工程，直接走 CLI 调用的同一入口 ``build_pack``（``preset="em"``），用
注入的验证替身覆盖：

1. 离线出包：平铺根层级、源文件/图像入包、指南留在包外；
2. 原始日志引擎与打包引擎错配告警；
3. 缺必备文献产物（``.bbl``）落盘前阻断；
4. 首次成功发布后，第二次验证失败必须保留旧 ZIP 与旧指南。
"""

import zipfile
from pathlib import Path

import pytest

from pytexmk.core.submission import EmPackError, EmValidation, build_pack


def _ok_validator(pages: int = 4):
    def validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
        return EmValidation(ok=True, engine=engine, pdf_pages=pages, backends=[], rounds=2)

    return validator


def _fail_validator():
    def validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
        return EmValidation(ok=False, engine=engine, error="编译进程退出码 5")

    return validator


def _make_project(tmp_path: Path, *, bibtex: bool = False, bbl: bool = True):
    root = tmp_path / "proj"
    root.mkdir()
    aux = root / "Auxiliary"
    aux.mkdir()
    out = root / "Build"
    out.mkdir()

    body = (
        "\\documentclass{article}\n"
        "\\input{Section/intro.tex}\n"
        "\\includegraphics{figs/fig1.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    (root / "main.tex").write_text(body, encoding="utf-8")
    (root / "Section").mkdir()
    (root / "Section" / "intro.tex").write_text("Intro.\n", encoding="utf-8")
    (root / "figs").mkdir()
    (root / "figs" / "fig1.png").write_bytes(b"\x89PNG fake")

    (aux / "main.fls").write_text(
        f"PWD {root}\n"
        f"INPUT {root / 'main.tex'}\n"
        f"INPUT {root / 'Section' / 'intro.tex'}\n"
        f"INPUT {root / 'figs' / 'fig1.png'}\n",
        encoding="utf-8",
    )

    aux_lines = ["\\relax"]
    if bibtex:
        (root / "refs.bib").write_text("@article{key,title={t}}\n", encoding="utf-8")
        aux_lines.append("\\citation{key}")
        aux_lines.append("\\bibdata{refs}")
        if bbl:
            (aux / "main.bbl").write_text(
                "\\begin{thebibliography}{1}\n", encoding="utf-8"
            )
    else:
        # 内嵌文献表：无需外部 .bbl
        aux_lines.append("\\bibcite{key}{1}")
    (aux / "main.aux").write_text("\n".join(aux_lines) + "\n", encoding="utf-8")

    (aux / "main.log").write_text(
        "This is pdfTeX, Version 3.141592653-2.6-0.9999999 (TeX Live)\n",
        encoding="utf-8",
    )
    (out / "main.pdf").write_bytes(b"%PDF-1.4 placeholder")
    return root, aux, out


def test_offline_em_publishes_flat_package_without_compiler(tmp_path):
    """离线出包：条目平铺到根层级，指南在包外。"""
    root, aux, out = _make_project(tmp_path)

    result = build_pack(
        root, "main", out, aux,
        preset="em", validator=_ok_validator(), engine="PdfLaTeX",
    )

    assert result.em_ok is True
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert {"main.tex", "intro.tex", "fig1.png"} <= names
    assert not any("/" in name for name in names)
    # 上传指南随包外发布，不进 ZIP
    assert result.notes_path is not None
    assert not any("notes" in name.lower() for name in names)
    assert result.em_entries


def test_offline_engine_mismatch_is_warned(tmp_path):
    """日志显示 pdfTeX，打包验证指定 XeLaTeX → 错配告警（不阻断）。"""
    root, aux, out = _make_project(tmp_path)

    result = build_pack(
        root, "main", out, aux,
        preset="em", validator=_ok_validator(), engine="XeLaTeX",
    )

    assert result.em_ok is True
    assert any("PdfLaTeX" in warning and "XeLaTeX" in warning for warning in result.warnings)


def test_offline_missing_required_bbl_blocks_before_publish(tmp_path):
    """BibTeX 工程缺本轮 ``.bbl``：阻断并列出必备产物。"""
    root, aux, out = _make_project(tmp_path, bibtex=True, bbl=False)

    with pytest.raises(EmPackError) as exc:
        build_pack(
            root, "main", out, aux,
            preset="em", validator=_ok_validator(),
        )

    assert "main.bbl" in exc.value.missing


def test_offline_second_failed_pack_retains_first_success(tmp_path):
    """两轮出包：首次成功发布，第二次验证失败保留旧 ZIP 与旧指南。"""
    root, aux, out = _make_project(tmp_path)

    first = build_pack(
        root, "main", out, aux,
        preset="em", validator=_ok_validator(), engine="PdfLaTeX",
    )
    assert first.em_ok is True
    old_bytes = first.zip_path.read_bytes()
    old_notes = first.notes_path.read_text(encoding="utf-8")

    second = build_pack(
        root, "main", out, aux,
        preset="em", validator=_fail_validator(), engine="PdfLaTeX",
    )

    assert second.em_ok is False
    assert second.zip_path == first.zip_path
    assert second.zip_path.read_bytes() == old_bytes
    assert second.notes_path == first.notes_path
    assert second.notes_path.read_text(encoding="utf-8") == old_notes
    zips = list((root / "Submission").glob("*.zip"))
    assert len(zips) == 1, "失败轮不得覆盖/新增最终 ZIP"
