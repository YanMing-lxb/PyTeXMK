"""Editorial Manager（EM）平铺投稿包单元测试。

覆盖：平铺与路径改写、同名冲突消歧、文献/索引产物自动入包、旧产物隔离、
指南逐文件一致性、验证失败保留上次成功包、动态路径阻断。

编译验证通过注入的 ``validator`` 替身完成，不启动真实 TeX 引擎。
"""

import zipfile
from pathlib import Path

import pytest

from pytexmk.base import i18n as language
from pytexmk.core.submission import (
    EmPackError,
    EmValidation,
    build_pack,
)
from pytexmk.core.submission import collect as _mod_collect
from pytexmk.core.submission import compat as _mod_compat
from pytexmk.core.submission import em_artifacts as _mod_em_artifacts
from pytexmk.core.submission import em_guide as _mod_em_guide
from pytexmk.core.submission import em_rewrite as _mod_em_rewrite
from pytexmk.core.submission import em_scan as _mod_em
from pytexmk.core.submission import pack as _mod_pack
from pytexmk.core.submission import verify as _mod_verify
from pytexmk.core.submission import verify_log as _mod_verify_log


def _ok_validator(pages: int = 5):
    def validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
        return EmValidation(ok=True, engine=engine, pdf_pages=pages, backends=[], rounds=2)

    return validator


def _fail_validator():
    def validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
        return EmValidation(
            ok=False,
            engine=engine,
            undefined_citations=["missing-key"],
            error="编译进程退出码 5",
        )

    return validator


def _layout(tmp_path: Path, main_body: str, *, extra: dict[str, str] | None = None) -> tuple[Path, Path, Path]:
    root = tmp_path / "proj"
    root.mkdir()
    aux = root / "Auxiliary"
    aux.mkdir()
    out = root / "Build"
    out.mkdir()
    (root / "main.tex").write_text(main_body, encoding="utf-8")
    for rel, content in (extra or {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root, aux, out


def _pack(root: Path, aux: Path, out: Path, **kwargs):
    kwargs.setdefault("submit_dir", root / "Submission")
    kwargs.setdefault("preset", "em")
    kwargs.setdefault("validator", _ok_validator())
    fls = aux / "main.fls"
    if not fls.exists():
        fls.write_text(f"PWD {root}\nINPUT {root / 'main.tex'}\n", encoding="utf-8")
    return build_pack(root, "main", out, aux, **kwargs)


# ── 平铺与路径改写 ──────────────────────────────────────────────────────


def test_flat_package_rewrites_nested_paths_to_root_names(tmp_path):
    body = (
        "\\documentclass{article}\n"
        "\\input{Section/intro.tex}\n"
        "\\includegraphics{figs/fig1.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "Section/intro.tex": "Intro.\n",
            "figs/fig1.png": b"\x89PNG fake",
        },
    )
    result = _pack(root, aux, out)

    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
        main = zf.read("main.tex").decode("utf-8")
    # 所有条目落在根层级，没有保留原目录；上传指南在包外，不进 ZIP
    assert not any("/" in name for name in names)
    assert {"main.tex", "intro.tex", "fig1.png"} <= names
    assert "\\input{intro.tex}" in main
    assert "\\includegraphics{fig1.png}" in main


def test_same_basename_collision_is_disambiguated(tmp_path):
    body = "\\documentclass{article}\n\\includegraphics{figs/a.png}\n\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={"figs/a.png": "png1", "img/a.png": "png2"},
    )
    (aux / "main.fls").write_text(
        f"PWD {root}\nINPUT {root / 'main.tex'}\n"
        f"INPUT {root / 'figs' / 'a.png'}\nINPUT {root / 'img' / 'a.png'}\n",
        encoding="utf-8",
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert "a.png" not in names
    assert {"figs-a.png", "img-a.png"} <= names


def test_unknown_suffix_flagged_in_warnings_and_guide(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body, extra={"data/notes.xyz": "raw"})
    result = _pack(root, aux, out, extra_files=["data/notes.xyz"])

    assert any("notes.xyz" in warning for warning in result.warnings)
    assert result.notes_path is not None
    guide = result.notes_path.read_text(encoding="utf-8")
    assert "notes.xyz" in guide
    assert "核对期刊是否允许" in guide
    with zipfile.ZipFile(result.zip_path) as zf:
        assert "pytexmk-submission-notes.txt" not in zf.namelist()


# ── 非法文件名 / 保留名阻断 ─────────────────────────────────────────────


def testinvalid_flat_name_helper_classifies_blocking_names():
    assert _mod_em.invalid_flat_name("fig:1.png") is not None
    assert _mod_em.invalid_flat_name("a*b.pdf") is not None
    assert _mod_em.invalid_flat_name("CON.png") is not None
    assert _mod_em.invalid_flat_name("lpt1.tex") is not None
    assert _mod_em.invalid_flat_name("fig1.png") is None


def testem_flatten_blocks_illegal_char_name(tmp_path):
    """含系统不接受字符的文件名落盘前阻断，不自动改名。"""
    root = tmp_path / "proj"
    root.mkdir()
    with pytest.raises(EmPackError) as exc:
        _mod_em.em_flatten(root, [root / "fig:1.png"])
    assert any("fig:1.png" in item and "不接受" in item for item in exc.value.missing)


def testem_flatten_blocks_windows_reserved_name(tmp_path):
    """Windows 保留名（CON/PRN/AUX/NUL/COMx/LPTx）落盘前阻断。"""
    root = tmp_path / "proj"
    root.mkdir()
    with pytest.raises(EmPackError) as exc:
        _mod_em.em_flatten(root, [root / "CON.png"])
    assert any("CON.png" in item and "保留名" in item for item in exc.value.missing)


# ── 文献与索引产物入包 ──────────────────────────────────────────────────


def test_bibtex_pack_collects_bbl_bib_and_bst(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "refs.bib": "@article{a, title={T}}",
            "plain.bst": "% bst",
            "Auxiliary/main.aux": "\\bibdata{refs}\n\\bibstyle{plain}\n",
            "Auxiliary/main.bbl": "% generated bbl\n",
        },
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert {"main.bbl", "refs.bib", "plain.bst"} <= names
    entries = {e["file"]: e["type"] for e in result.em_entries}
    assert entries["main.bbl"] == "Manuscript"
    assert entries["refs.bib"] == "Manuscript"


def test_embedded_thebibliography_needs_no_bbl(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={"Auxiliary/main.aux": "\\bibcite{a}{1}\n"},
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert not any(name.endswith(".bbl") for name in names)


def test_bibtex_aux_with_bibcite_still_collects_bbl(tmp_path):
    """收敛后的 BibTeX .aux 同时含 \\bibdata 与 \\bibcite：外部后端优先，漏收 .bbl 回归。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "refs.bib": "@article{a, title={T}}",
            "Auxiliary/main.aux": "\\bibdata{refs}\n\\bibcite{a}{1}\n",
            "Auxiliary/main.bbl": "% generated bbl\n",
        },
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert "main.bbl" in names
    assert "refs.bib" in names


def test_bib2gls_only_collects_glstex_without_bib_backend(tmp_path):
    """纯 bib2gls 工程（无 \\bibdata）也必须识别并收录 .glstex。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "gloss.bib": "@misc{term, title={T}}",
            "Auxiliary/main.aux": "\\glsxtr@record{term}{label}\n",
            "Auxiliary/main.glstex": "% generated glstex\n",
        },
    )
    (aux / "main.fls").write_text(
        f"PWD {root}\nINPUT {root / 'main.tex'}\nINPUT {root / 'gloss.bib'}\n",
        encoding="utf-8",
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert "main.glstex" in names
    assert "gloss.bib" in names


def test_unofficial_index_artifact_listed_for_review(tmp_path):
    """.glstex 等官方指南未列举的产物必须在指南"需核对"清单中标出。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "Auxiliary/main.aux": "\\glsxtr@record{term}{label}\n",
            "Auxiliary/main.glstex": "% generated glstex\n",
        },
    )
    result = _pack(root, aux, out)
    notes = result.notes_path.read_text(encoding="utf-8")
    assert "需核对" in notes
    assert "main.glstex" in notes


def test_graphicspath_nested_image_resolved_and_flattened(tmp_path):
    """\\graphicspath 声明的前缀目录下、省略子路径的插图必须被解析并平铺。"""
    body = (
        "\\documentclass{article}\n"
        "\\graphicspath{{assets/diagrams/}}\n"
        "\\includegraphics{fig1.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(
        tmp_path, body, extra={"assets/diagrams/fig1.png": b"\x89PNG fake"}
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
        main = zf.read("main.tex").decode("utf-8")
    assert "fig1.png" in names
    assert "\\includegraphics{fig1.png}" in main


def test_graphicspath_multiple_adjacent_dirs_all_resolved(tmp_path):
    """多目录相邻写法 ``{{a/}{b/}}``：第二个及以后目录下的插图也必须被解析。"""
    body = (
        "\\documentclass{article}\n"
        "\\graphicspath{{figs/}{plots/}}\n"
        "\\includegraphics{bar.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(
        tmp_path, body, extra={"plots/bar.png": b"\x89PNG fake"}
    )
    prefixes = [p.name for p in _mod_em.graphics_prefixes(root, body)]
    assert "plots" in prefixes
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
        main = zf.read("main.tex").decode("utf-8")
    assert "bar.png" in names
    assert "\\includegraphics{bar.png}" in main


def test_graphicspath_comma_separated_dirs_all_resolved(tmp_path):
    """逗号分隔写法 ``{{a/},{b/},}``：空末项按当前目录忽略，其余目录生效。"""
    body = (
        "\\documentclass{article}\n"
        "\\graphicspath{{figs/},{plots/},}\n"
        "\\includegraphics{dot.pdf}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(
        tmp_path, body, extra={"plots/dot.pdf": b"%PDF fake"}
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
        main = zf.read("main.tex").decode("utf-8")
    assert "dot.pdf" in names
    assert "\\includegraphics{dot.pdf}" in main


def test_biber_pack_collects_bbl_and_bib(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "refs.bib": "@article{a, title={T}}",
            "Auxiliary/main.aux": "\\abx@aux@refcontext{default}\n",
            "Auxiliary/main.bcf": "<bcf:datasource>refs.bib</bcf:datasource>",
            "Auxiliary/main.bbl": "% generated bbl\n",
        },
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert {"main.bbl", "refs.bib"} <= names


def test_glossaries_collects_input_output_and_log(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "Auxiliary/main.aux": "\\@newglossary{main}{glg}{gls}{glo}\n",
            "Auxiliary/main.glo": "glo",
            "Auxiliary/main.gls": "gls",
            "Auxiliary/main.glg": "glg",
        },
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert {"main.glo", "main.gls", "main.glg"} <= names


def test_nomencl_trio_and_named_index_collected(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "Auxiliary/main.aux": "",
            "Auxiliary/main.nlo": "nlo",
            "Auxiliary/main.nls": "nls",
            "Auxiliary/main.ilg": "ilg",
            "Auxiliary/author.idx": "idx",
            "Auxiliary/author.ind": "ind",
            "Auxiliary/author.ilg": "ilg",
        },
    )
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    assert {"main.nlo", "main.nls", "main.ilg"} <= names
    assert {"author.idx", "author.ind", "author.ilg"} <= names


def test_official_index_trio_not_flagged_for_review(tmp_path):
    """.nlo/.nls/.ilg 属官方指南列举的 Manuscript，不进「需核对」清单。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "Auxiliary/main.aux": "",
            "Auxiliary/main.nlo": "nlo",
            "Auxiliary/main.nls": "nls",
            "Auxiliary/main.ilg": "ilg",
        },
    )
    result = _pack(root, aux, out)
    guide = result.notes_path.read_text(encoding="utf-8")
    entries = {e["file"]: e["type"] for e in result.em_entries}
    for name in ("main.nlo", "main.nls", "main.ilg"):
        assert entries[name] == "Manuscript"
    review_section = guide.split("## 需核对的文件")[-1] if "## 需核对的文件" in guide else ""
    assert "main.nlo" not in review_section
    assert "main.nls" not in review_section
    assert "main.ilg" not in review_section


def test_missing_required_artifact_stops_publish(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={
            "Auxiliary/main.aux": "\\bibdata{refs}\n",
            # 缺 main.bbl 与 refs.bib
        },
    )
    with pytest.raises(EmPackError) as exc_info:
        _pack(root, aux, out)
    assert exc_info.value.missing


# ── 指南一致性 ──────────────────────────────────────────────────────────


def test_guide_covers_every_entry_with_type_and_order(tmp_path):
    body = (
        "\\documentclass{article}\n"
        "\\includegraphics{figs/fig1.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(
        tmp_path,
        body,
        extra={"figs/fig1.png": "png", "refs.bib": "@book{b}"},
    )
    result = _pack(root, aux, out)

    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
    guide = result.notes_path.read_text(encoding="utf-8")

    packaged = names
    guide_files = {e["file"] for e in result.em_entries}
    assert packaged == guide_files

    orders = [e["order"] for e in result.em_entries]
    assert orders == sorted(orders)
    # 主稿第一位，图像最后一位
    assert result.em_entries[0]["file"] == "main.tex"
    assert result.em_entries[-1]["type"] == "Figure"
    for entry in result.em_entries:
        assert entry["file"] in guide
        assert entry["type"] in guide
    # 说明文件本身不进上传清单，也不在 ZIP 内
    assert "pytexmk-submission-notes.txt" not in guide_files
    assert "pytexmk-submission-notes.txt" not in names


def test_guide_excludes_wallclock_timestamp_pages_from_validation(tmp_path):
    """包内指南不写墙钟时间/引擎版本（保证 reproducible 哈希稳定）；页数取本次验证 PDF。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body)
    result = _pack(root, aux, out, validator=_ok_validator(7))
    assert result.pdf_pages == 7
    notes = result.notes_path.read_text(encoding="utf-8")
    assert "生成时间" not in notes
    assert "引擎版本" not in notes


def test_input_tex_classified_as_manuscript(tmp_path):
    """被 \\input 的章节 .tex 统一归 Manuscript，不再有独立表格类别。"""
    body = "\\documentclass{article}\n\\input{tabs/t1.tex}\n\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body, extra={"tabs/t1.tex": "Table body.\n"})
    result = _pack(root, aux, out)
    entries = {e["file"]: e["type"] for e in result.em_entries}
    assert entries["t1.tex"] == "Manuscript"


def test_figure_pdf_classified_as_figure(tmp_path):
    body = "\\documentclass{article}\n\\includegraphics{figs/chart.pdf}\n\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body, extra={"figs/chart.pdf": b"% pdf"})
    result = _pack(root, aux, out)
    entries = {e["file"]: e["type"] for e in result.em_entries}
    assert entries["chart.pdf"] == "Figure"


def test_bst_style_collected_and_rewritten(tmp_path):
    """\\bibliographystyle{styles/custom} 的 .bst 须收集并改写为平铺名（不保留旧路径）。"""
    body = (
        "\\documentclass{article}\n"
        "\\bibliographystyle{styles/custom}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(tmp_path, body, extra={"styles/custom.bst": "% custom style\n"})
    result = _pack(root, aux, out)
    with zipfile.ZipFile(result.zip_path) as zf:
        names = set(zf.namelist())
        main = zf.read("main.tex").decode("utf-8")
    assert "custom.bst" in names
    assert "\\bibliographystyle{custom.bst}" in main


def test_reproducible_zip_digest_stable_across_packs(tmp_path):
    """reproducible=true 时，同一工程两次出包的 ZIP 摘要必须一致（包内无墙钟时间）。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"

    def digest(where: Path) -> str:
        where.mkdir(parents=True, exist_ok=True)
        root, aux, out = _layout(where, body)
        return _pack(root, aux, out, reproducible=True).sha256

    assert digest(tmp_path / "a") == digest(tmp_path / "b")


def test_guide_lists_sources_and_flags_source_hint(tmp_path):
    """指南保留逐文件清单，并给出 LaTeX source files 上传提示。"""
    body = (
        "\\documentclass{article}\n"
        "\\input{chapter/sec.tex}\n"
        "\\includegraphics{figs/fig.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(
        tmp_path, body, extra={"chapter/sec.tex": "S.\n", "figs/fig.png": b"\x89PNG fake"}
    )
    result = _pack(root, aux, out)
    notes = result.notes_path.read_text(encoding="utf-8")
    assert "顺序 | EM 类型 | 文件 | 用途" in notes
    assert "|---|---|---|---|" in notes
    assert "sec.tex" in notes and "fig.png" in notes
    assert "LaTeX source files" in notes


# ── 验证失败保留旧包 ─────────────────────────────────────────────────────


def test_validation_failure_keeps_previous_zip_and_writes_diagnostic(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body)
    submit = root / "Submission"
    submit.mkdir()
    previous = submit / "main-em-submission.zip"
    previous.write_bytes(b"previous successful archive")
    previous_notes = submit / "main-em-submission-notes.md"
    previous_notes.write_text("old guide", encoding="utf-8")

    result = _pack(root, aux, out, validator=_fail_validator())

    assert result.em_ok is False
    assert previous.read_bytes() == b"previous successful archive"
    # 上次成功包对应的指南一并保留，不被本次失败覆盖
    assert previous_notes.read_text(encoding="utf-8") == "old guide"
    assert result.notes_path == previous_notes
    assert result.log_path is not None
    log = result.log_path.read_text(encoding="utf-8")
    assert "未通过" in log
    assert "missing-key" in log
    # 诊断日志需回链到保留的上次成功包指南
    assert previous_notes.name in log
    # 交付目录保留旧 ZIP、旧指南与本次诊断日志
    assert sorted(p.name for p in submit.iterdir()) == [
        "main-em-submission-notes.md",
        "main-em-submission.log",
        "main-em-submission.zip",
    ]


def test_delivery_dir_contains_only_zip_log_and_guide_on_success(tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body)
    _pack(root, aux, out)
    submit = root / "Submission"
    assert sorted(p.name for p in submit.iterdir()) == [
        "main-em-submission-notes.md",
        "main-em-submission.log",
        "main-em-submission.zip",
    ]


def _warning_validator():
    """验证构建通过，但留有未定义交叉引用 / 文献引用（告警级，不阻断发布）。"""

    def validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
        return EmValidation(
            ok=True,
            engine=engine,
            pdf_pages=5,
            undefined_refs=["sec:intro"],
            undefined_citations=["missing-key"],
        )

    return validator


def test_undefined_refs_and_citations_are_warnings_not_blockers(tmp_path):
    """未定义引用 / 文献只记告警，候选包照常发布，面板与日志按告警口径列出。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body)
    result = _pack(root, aux, out, validator=_warning_validator())

    assert result.em_ok is True
    assert result.zip_path.exists()
    assert any("sec:intro" in warning for warning in result.warnings)
    assert any("missing-key" in warning for warning in result.warnings)

    log = result.log_path.read_text(encoding="utf-8")
    assert "候选 ZIP 本机编译验证通过" in log
    assert "未定义交叉引用: sec:intro" in log
    assert "未定义文献引用: missing-key" in log
    # 指南结论仍是“通过”：告警级信号不翻转发布结论。
    guide = result.notes_path.read_text(encoding="utf-8")
    assert "本机编译验证: 通过" in guide


def _missing_file_validator():
    def validator(unpacked, project_name, engine, *, shell_escape, interaction, extra_args, max_extra):
        return EmValidation(ok=False, engine=engine, missing_files=["figs/chart.png"])

    return validator


def test_missing_files_still_blocks_release(tmp_path):
    """阻断级：缺失文件仍保留上次成功 ZIP，候选包不落发布目录。"""
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body)
    submit = root / "Submission"
    submit.mkdir()
    previous = submit / "main-em-submission.zip"
    previous.write_bytes(b"previous successful archive")
    previous_notes = submit / "main-em-submission-notes.md"
    previous_notes.write_text("old guide", encoding="utf-8")

    result = _pack(root, aux, out, validator=_missing_file_validator())

    assert result.em_ok is False
    assert previous.read_bytes() == b"previous successful archive"
    log = result.log_path.read_text(encoding="utf-8")
    assert "未通过" in log
    assert "figs/chart.png" in log


# ── 动态路径阻断 ───────────────────────────────────────────────────────


def test_dynamic_path_is_reported_with_line_and_blocks(tmp_path):
    body = (
        "\\documentclass{article}\n"
        "\\usepackage{graphicx}\n"
        "\\includegraphics{\\figdir/x.png}\n"
        "\\begin{document}x\\end{document}\n"
    )
    root, aux, out = _layout(tmp_path, body)
    with pytest.raises(EmPackError) as exc_info:
        _pack(root, aux, out)
    assert any("main.tex:3" in item for item in exc_info.value.missing)
    assert any("动态路径" in item for item in exc_info.value.missing)


# ── 多语言 ──────────────────────────────────────────────────────────────


def _refresh_submission_locale() -> None:
    """submission 域实现模块各持有模块级 ``_``；刷新译文须逐模块赋值。"""
    for module in (
        _mod_compat,
        _mod_collect,
        _mod_em,
        _mod_em_artifacts,
        _mod_em_guide,
        _mod_em_rewrite,
        _mod_pack,
        _mod_verify,
        _mod_verify_log,
    ):
        module._ = language.set_language("submission")


@pytest.fixture
def en_submission_locale(monkeypatch):
    """切到英文 locale 并刷新 submission 域翻译；用例结束后还原中文缓存。"""
    language.get_locale_lang.cache_clear()
    language.set_language.cache_clear()
    monkeypatch.setattr(language, "get_locale_lang", lambda: "en_US")
    _refresh_submission_locale()
    yield
    monkeypatch.undo()
    language.get_locale_lang.cache_clear()
    language.set_language.cache_clear()
    _refresh_submission_locale()


def test_em_guide_english_locale_uses_translations(en_submission_locale, tmp_path):
    body = "\\documentclass{article}\\begin{document}x\\end{document}\n"
    root, aux, out = _layout(tmp_path, body)
    result = _pack(root, aux, out)
    guide = result.notes_path.read_text(encoding="utf-8")
    assert "Order | EM type | File | Purpose" in guide
    assert "Upload notes" in guide
    # 英文指南不应残留中文段落标题
    assert "需核对" not in guide
    assert "上传说明" not in guide
    # 诊断日志的指南回链同样走英文译文
    log = result.log_path.read_text(encoding="utf-8")
    assert "Upload guide" in log
    assert "上传指南" not in log


def test_default_validator_runs_validation_build_quiet(monkeypatch, tmp_path):
    """EM 验证构建复用主编译流程，但须静默内部横幅 / 检测报告 / 收尾横幅。"""
    from pytexmk.core import engine

    captured: dict = {}

    def fake_run(plan, **kwargs):
        captured["quiet"] = plan.quiet
        captured.update(kwargs)
        return None

    monkeypatch.setattr(engine, "run", fake_run)
    unpacked = tmp_path / "unpacked"
    unpacked.mkdir()
    _mod_verify._default_em_validator(
        unpacked,
        "main",
        "PdfLaTeX",
        shell_escape="true",
        interaction=None,
        extra_args=None,
        max_extra=8,
    )
    assert captured["quiet"] is True
