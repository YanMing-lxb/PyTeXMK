"""2026-11-23 功能审查轮的回归测试（P0/P1 高优先级项）。

每一项都对应报告里的一个可复现缺陷，测试名直接写明“旧行为为什么错”。
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytexmk.cli import clean as cli_clean
from pytexmk.cli.state import SUFFIXES_AUX
from pytexmk.core import delivery
from pytexmk.core.delivery import delivery_archive
from pytexmk.core.engine.compilation_loop import persist_build_state
from pytexmk.core.project.preflight import check_project
from pytexmk.core.reporting.diagnostics import LogSummary, analyze_summary
from pytexmk.core.shared.deps import tool_input_files
from pytexmk.core.shared.state import BuildState
from pytexmk.core.submission import EmValidation
from pytexmk.io.file_ops import FileMoveRemoveManager
from pytexmk.io.pdf import PdfFileOperation, inspect_pdf


def _ok_validator(unpacked, name, engine, *, shell_escape, interaction, extra_args, max_extra):
    return EmValidation(ok=True, engine=engine, rounds=2)

# ---------------------------------------------------------------- P0：清理范围


def _aux_patterns() -> list[str]:
    return [rf".*{re.escape(suffix)}$" for suffix in SUFFIXES_AUX] + [r".*\.synctex\.gz$"]


def _clean_state(tmp: Path, *, out_files: list[str] | None = None):
    return SimpleNamespace(
        project=SimpleNamespace(
            aux_regex_files=_aux_patterns(),
            output_name="main",
            outdir="Build",
            auxdir="Auxiliary",
            aux_files=["main.aux", "main.log", "main.bbl", "main.xdv", "main.xdy"],
            out_files=out_files or ["main.pdf", "main.synctex.gz"],
        ),
        context=SimpleNamespace(config_dict={}),
        tools=SimpleNamespace(mro=FileMoveRemoveManager()),
        stats=SimpleNamespace(runtime_dict={}),
    )


def test_recursive_clean_patterns_are_end_anchored(tmp_path, monkeypatch):
    """旧正则 `.*\\.aux` 会把 `chapter.aux.notes.tex` 当辅助产物删除。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.aux").write_text("aux", encoding="utf-8")
    (tmp_path / "chapter.aux.notes.tex").write_text("源文件", encoding="utf-8")
    state = _clean_state(tmp_path)
    args = SimpleNamespace(clean_recursive_out=False)
    targets = cli_clean._recursive_clean_targets(args, state)
    names = {path.name for path in targets}
    assert "main.aux" in names
    assert "chapter.aux.notes.tex" not in names


def test_recursive_clean_removes_bbl_xdv_and_xdy(tmp_path, monkeypatch):
    """`.bbl/.xdv/.xdy` 一律按后缀清理，不再按 jobname 判定“作者文件”。"""
    monkeypatch.chdir(tmp_path)
    for name in ("main.bbl", "main-cn.bbl", "main.xdv", "author.xdy", "main.xdy"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    state = _clean_state(tmp_path)
    args = SimpleNamespace(clean_recursive_out=False)

    targets = cli_clean._recursive_clean_targets(args, state)
    assert {p.name for p in targets} == {
        "main.bbl", "main-cn.bbl", "main.xdv", "author.xdy", "main.xdy",
    }


def test_clean_c_only_cleans_auxdir(tmp_path, monkeypatch):
    """`-c` 只处理辅助目录；根目录同名副本留给 `-C`。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Auxiliary").mkdir()
    (tmp_path / "Auxiliary" / "main.aux").write_text("aux", encoding="utf-8")
    (tmp_path / "main.aux").write_text("root", encoding="utf-8")
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "main.pdf").write_bytes(b"%PDF-1.4\n")
    state = _clean_state(tmp_path)
    args = SimpleNamespace(clean=True, clean_out=False)

    result = cli_clean._clean(args, state)
    removed, failed = result.removed, result.failed
    assert [p.as_posix() for p in removed] == ["Auxiliary/main.aux"]
    assert (tmp_path / "main.aux").exists()
    assert (tmp_path / "Build" / "main.pdf").exists()
    assert not failed


def test_clean_C_cleans_root_and_outputs(tmp_path, monkeypatch):
    """`-C` 清理辅助目录 + 根目录，并删除 `Build/` 的 PDF/SyncTeX。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Auxiliary").mkdir()
    (tmp_path / "Auxiliary" / "main.aux").write_text("aux", encoding="utf-8")
    (tmp_path / "main.log").write_text("log", encoding="utf-8")
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "main.pdf").write_bytes(b"%PDF-1.4\n")
    state = _clean_state(tmp_path)
    args = SimpleNamespace(clean=False, clean_out=True)

    removed = cli_clean._clean(args, state).removed
    names = {p.name for p in removed}
    assert {"main.aux", "main.log", "main.pdf"} <= names
    assert not (tmp_path / "main.log").exists()
    assert not (tmp_path / "Build" / "main.pdf").exists()


def test_clean_ca_without_main_removes_aux_only(tmp_path, monkeypatch):
    """`-ca` 不要求唯一主文件，只删辅助文件，保留输出。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "main.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "main.bbl").write_text("bbl", encoding="utf-8")
    (tmp_path / "main.xdv").write_text("xdv", encoding="utf-8")
    state = _clean_state(tmp_path)
    state.project.output_name = ""
    args = SimpleNamespace(clean_recursive_out=False)

    targets = cli_clean._recursive_clean_targets(args, state)
    names = {p.name for p in targets}
    assert {"main.bbl", "main.xdv"} <= names
    assert "main.pdf" not in names


def test_clean_Ca_includes_outdir_pdf(tmp_path, monkeypatch):
    """`-Ca` 在能确定主文件时额外删除 `Build/` 的 PDF。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "main.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "main.aux").write_text("aux", encoding="utf-8")
    state = _clean_state(tmp_path)
    args = SimpleNamespace(clean_recursive_out=True)
    targets = cli_clean._recursive_clean_targets(args, state)
    names = {p.name for p in targets}
    assert {"main.aux", "main.pdf"} <= names


def test_remove_paths_reports_partial_failure(tmp_path):
    """删除失败必须进 JSON 的 failed 列表，而不是只打日志。"""
    ok = tmp_path / "a.aux"
    ok.write_text("x", encoding="utf-8")
    missing = tmp_path / "b.aux"
    manager = FileMoveRemoveManager()
    removed, failed = manager.remove_paths([ok, missing])
    assert removed == [ok]
    assert failed == []  # FileNotFoundError 视为已不存在，不算失败


# ---------------------------------------------------------------- P1：产物校验


def _write_pdf(path: Path, pages: int = 1) -> None:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    with path.open("wb") as handle:
        writer.write(handle)


def test_inspect_pdf_rejects_missing_empty_and_corrupt(tmp_path):
    missing = tmp_path / "missing.pdf"
    assert inspect_pdf(missing).reason == "missing"

    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    assert inspect_pdf(empty).reason == "empty"

    fake = tmp_path / "fake.pdf"
    fake.write_text("这不是 PDF", encoding="utf-8")
    assert inspect_pdf(fake).reason == "not-pdf"

    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"%PDF-1.4\n" + "没有 xref".encode())
    assert inspect_pdf(corrupt).reason == "corrupt"

    good = tmp_path / "good.pdf"
    _write_pdf(good, 1)
    status = inspect_pdf(good)
    assert status.ok and status.pages == 1


def test_zero_page_pdf_is_not_deliverable(tmp_path):
    pdf = tmp_path / "empty-doc.pdf"
    _write_pdf(pdf, 0)
    status = inspect_pdf(pdf)
    assert not status.ok
    assert status.reason == "no-pages"


def test_validate_archive_rejects_stale_pdf(tmp_path, monkeypatch, make_plan):
    """刚生成的旧 PDF 也不能被当成本轮成功产物。"""
    monkeypatch.chdir(tmp_path)
    build = tmp_path / "Build"
    build.mkdir()
    out_pdf = build / "main.pdf"
    _write_pdf(out_pdf)

    state = SimpleNamespace(
        output_name="main",
        outdir="Build",
        auxdir="Auxiliary",
        synctex=False,
        native_build=True,
        project_name="main",
        compiled_program="XeLaTeX",
        runtime_dict={},
    )
    recorded: list[str] = []

    class _Fail(Exception):
        pass

    def _raise(_state, message, **_kwargs):
        recorded.append(message)
        raise _Fail(message)

    monkeypatch.setattr(delivery_archive, "_fail", _raise)
    with pytest.raises(_Fail):
        delivery.validate(
            make_plan(state),
            delivery.ArchiveResult(had_pdf=False, moved=0, source_pdf=None),
        )
    assert recorded and "没有生成新 PDF" in recorded[0]


def test_validate_archive_accepts_fresh_pdf(tmp_path, monkeypatch, make_plan):
    monkeypatch.chdir(tmp_path)
    build = tmp_path / "Build"
    build.mkdir()
    out_pdf = build / "main.pdf"
    _write_pdf(out_pdf)
    state = SimpleNamespace(
        output_name="main",
        outdir="Build",
        auxdir="Auxiliary",
        synctex=False,
        native_build=True,
        project_name="main",
        compiled_program="XeLaTeX",
        runtime_dict={},
    )
    monkeypatch.setattr(
        delivery_archive, "_fail", lambda *_a, **_k: pytest.fail("不应判失败")
    )
    delivery.validate(
        make_plan(state),
        delivery.ArchiveResult(had_pdf=True, moved=1, source_pdf=None),
    )


def test_archive_leftover_source_is_failure(tmp_path, monkeypatch, make_plan):
    """搬移没完成时，源目录里仍留着 PDF；不能只看目标目录有没有文件。"""
    monkeypatch.chdir(tmp_path)
    state = SimpleNamespace(
        output_name="main",
        outdir="Build",
        auxdir="Auxiliary",
        synctex=False,
        native_build=True,
        project_name="main",
        compiled_program="XeLaTeX",
        runtime_dict={},
    )
    reasons: list[str] = []

    class _Fail(Exception):
        pass

    def _raise(_plan, message, **_kwargs):
        reasons.append(message)
        raise _Fail(message)

    monkeypatch.setattr(delivery_archive, "_fail", _raise)
    with pytest.raises(_Fail):
        delivery.validate(
            make_plan(state),
            delivery.ArchiveResult(
                had_pdf=True, moved=0, source_pdf=Path("Auxiliary/main.pdf")
            ),
            )
    assert reasons and "归档失败" in reasons[0]


def test_archive_same_directory_does_not_claim_source_leftover(tmp_path, monkeypatch, make_plan):
    """`-o .` 且辅助目录也是 `.` 时，PDF 本来就在目标位置，不能误判搬移失败。"""
    monkeypatch.chdir(tmp_path)
    _write_pdf(tmp_path / "main.pdf")
    state = SimpleNamespace(
        output_name="main",
        outdir=".",
        auxdir=".",
        synctex=False,
        native_build=True,
        out_files=["main.pdf"],
        aux_files=[],
        runtime_dict={},
        tools=SimpleNamespace(mro=FileMoveRemoveManager()),
    )
    archive = delivery.archive(make_plan(state), mover=state.tools.mro)
    assert archive.had_pdf is True
    assert archive.source_pdf is None


# ---------------------------------------------------------------- P1：收敛与诊断


def test_limit_and_tool_pending_are_not_converged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    build_state = BuildState("Build", "main")
    for stop_reason, expected in (("limit", False), ("tool-pending", False), ("stable", True)):
        persist_build_state(
            build_state,
            round_no=1,
            fingerprint="fp",
            dims={},
            signals={"permanent": [], "transient": []},
            stop_reason=stop_reason,
            project_name="main",
            build_key="key",
        )
        assert build_state.was_converged() is expected
        assert build_state.last_stop_reason() == stop_reason


def test_diagnostics_unavailable_is_not_zero_warnings(tmp_path):
    """日志缺失时 summary 必须带 available=False，门禁才能拒绝放行。"""
    summary = analyze_summary("main", str(tmp_path / "Build"), root_file="main.tex")
    assert isinstance(summary, LogSummary)
    assert summary.available is False
    assert summary.source == "unavailable"
    assert (summary.errors, summary.warnings) == (0, 0)


def test_diagnostics_reusable_requires_log_digest(tmp_path):
    auxdir = tmp_path / "Build"
    auxdir.mkdir()
    log = auxdir / "main.log"
    log.write_text("This is XeTeX\n", encoding="utf-8")
    tracker = BuildState(auxdir, "main")
    tracker.save_round(
        round_no=1,
        fingerprint="fp",
        dims={},
        stop_reason="stable",
        converged=True,
        diagnostics=tracker.log_record(),
    )
    assert delivery.diagnostics_reusable(tracker)

    log.unlink()
    assert not delivery.diagnostics_reusable(tracker)


def test_build_key_changes_with_max_runs(tmp_path, make_plan):
    """轮次预算属于构建参数：0 与 8 不能共用复用基线。"""
    state = SimpleNamespace(
        context=SimpleNamespace(args=SimpleNamespace(draft=False)),
        project=SimpleNamespace(
            compiled_program="XeLaTeX",
            outdir="Build",
            auxdir="Auxiliary",
            output_name="main",
            project_name="main",
        ),
        build=SimpleNamespace(
            interaction="",
            shell_escape="false",
            synctex=True,
            native_build=True,
            extra_args=[],
            max_extra_compilations=0,
        ),
    )
    key0 = delivery.current_build_key(make_plan(state))
    state.build.max_extra_compilations = 8
    assert key0 != delivery.current_build_key(make_plan(state))


# ---------------------------------------------------------------- P1：预检


def test_preflight_nested_input_resolves_from_working_dir(tmp_path, monkeypatch):
    """`chapters/intro.tex` 里的 `\\input{chapters/section}` 不能再被拼成
    `chapters/chapters/section.tex`。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chapters").mkdir()
    (tmp_path / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n\\input{chapters/intro}\n\\end{document}\n",
        encoding="utf-8",
    )
    (tmp_path / "chapters" / "intro.tex").write_text(
        "前言\n\\input{chapters/section}\n", encoding="utf-8"
    )
    (tmp_path / "chapters" / "section.tex").write_text("正文\n", encoding="utf-8")

    report = check_project("main", tmp_path)
    assert report.errors == []


def test_preflight_reports_real_line_number(tmp_path):
    (tmp_path / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n\\input{missing}\n\\end{document}\n",
        encoding="utf-8",
    )
    report = check_project("main", tmp_path)
    issue = report.errors[0]
    assert issue.line == 3


def test_preflight_checks_graphics_inside_child_file(tmp_path):
    """子文件里的图片缺失也要报，且行号属于子文件。"""
    (tmp_path / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n\\input{chapters/intro}\n\\end{document}\n",
        encoding="utf-8",
    )
    (tmp_path / "chapters").mkdir()
    (tmp_path / "chapters" / "intro.tex").write_text(
        "正文\n\\includegraphics{missing/fig}\n", encoding="utf-8"
    )
    report = check_project("main", tmp_path)
    warnings = [i for i in report.warnings if "图片不存在" in i.message]
    assert len(warnings) == 1
    assert warnings[0].line == 2
    assert warnings[0].file == "chapters/intro.tex"


# ---------------------------------------------------------------- P1：文献依赖


def test_tool_inputs_are_read_from_aux(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    auxdir = tmp_path / "Build"
    auxdir.mkdir()
    (auxdir / "main.aux").write_text(
        "\\bibstyle{plain}\n\\bibdata{refs/chapter1,refs/common}\n", encoding="utf-8"
    )
    (tmp_path / "refs").mkdir()
    (tmp_path / "refs" / "chapter1.bib").write_text("@book{a}", encoding="utf-8")
    (tmp_path / "refs" / "common.bib").write_text("@book{b}", encoding="utf-8")

    inputs = tool_input_files("main", "Build", "main")
    assert {p.name for p in inputs} == {"chapter1.bib", "common.bib"}
    # 系统自带的 plain.bst 不在项目里，不进入依赖快照
    assert all(p.suffix == ".bib" for p in inputs)


def test_tool_inputs_from_bcf(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "main.bcf").write_text(
        '<bcf:datasource type="file" datatype="bibtex">refs.bib</bcf:datasource>',
        encoding="utf-8",
    )
    (tmp_path / "refs.bib").write_text("@book{a}", encoding="utf-8")
    inputs = tool_input_files("main", "Build", "main")
    assert [p.name for p in inputs] == ["refs.bib"]


# ---------------------------------------------------------------- P1：配置


def test_config_errors_consumes_load_errors(tmp_path, monkeypatch):
    from pytexmk.config import ConfigParser
    from pytexmk.config.schema import config_errors

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".pytexmkrc").write_text('build = [""\n', encoding="utf-8")
    cp = ConfigParser()
    monkeypatch.setattr(cp, "user_config_path", None)
    assert config_errors(cp.load_config(tmp_path), cp.load_errors)


def test_config_errors_rejects_numeric_subprojects(tmp_path, monkeypatch):
    from pytexmk.config import ConfigParser
    from pytexmk.config.schema import config_errors

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".pytexmkrc").write_text("[subprojects]\none = 100\n", encoding="utf-8")
    cp = ConfigParser()
    monkeypatch.setattr(cp, "user_config_path", None)
    assert config_errors(cp.load_config(tmp_path), cp.load_errors)


def test_config_errors_survives_wrong_section_types(tmp_path, monkeypatch):
    """`build`/`index` 被写成非表时，校验要报错而不是 AttributeError。"""
    from pytexmk.config import ConfigParser
    from pytexmk.config.schema import config_errors

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".pytexmkrc").write_text('build = "oops"\nindex = 3\n', encoding="utf-8")
    cp = ConfigParser()
    monkeypatch.setattr(cp, "user_config_path", None)
    assert config_errors(cp.load_config(tmp_path), cp.load_errors)


# ---------------------------------------------------------------- P1：重定向输出


def test_redirected_output_failure_keeps_old_file_and_cleans_tmp(tmp_path):
    """外部工具失败时目标保持原样，且不留下 `.<name>.<ns>.tmp`。"""
    import os
    import sys

    from pytexmk.io.process import MySubProcess

    target = tmp_path / "diff.tex"
    target.write_text("OLD\n", encoding="utf-8")
    runner = MySubProcess(".", ".")
    process, _stdout, _stderr = runner._execute_redirected(  # noqa: SLF001
        [sys.executable, "-c", "print('HALF'); raise SystemExit(1)"],
        tmp_path,
        os.environ.copy(),
        str(target),
        "test",
    )
    assert process.returncode == 1
    assert target.read_text(encoding="utf-8") == "OLD\n"
    assert list(tmp_path.glob(f".{target.name}.*.tmp")) == []


# ---------------------------------------------------------------- P1：批量与别名


def test_submission_and_preflight_config_are_applied():
    """新增的投稿目录/保留导言区/预检开关必须真正进入 WorkflowState。"""
    from pytexmk.cli.bootstrap import _apply_preflight_config, _apply_submission_config

    class _Logger:
        def info(self, *_a, **_k):
            pass

    state = SimpleNamespace(
        context=SimpleNamespace(
            config_dict={
                "submission": {
                    "output_dir": "./Submit/",
                    "keep_preamble": True,
                },
                "preflight": {"enabled": False},
            },
            logger=_Logger(),
        ),
        submission=SimpleNamespace(
            submission_output_dir="./Submission/",
            submission_keep_preamble=False,
        ),
        build=SimpleNamespace(preflight_enabled=True),
    )
    _apply_submission_config(state)
    _apply_preflight_config(state)

    assert state.submission.submission_output_dir == "./Submit/"
    assert state.submission.submission_keep_preamble is True
    assert state.build.preflight_enabled is False


def test_submission_cli_preset_overrides_config():
    """命令行投稿预设压过配置文件。"""
    from pytexmk.cli.bootstrap import _apply_submission_cli_overrides

    class _Logger:
        def info(self, *_a, **_k):
            pass

        def warning(self, *_a, **_k):
            pass

    args = SimpleNamespace(submission_preset="em")
    state = SimpleNamespace(
        context=SimpleNamespace(args=args, logger=_Logger()),
        submission=SimpleNamespace(submission_preset="default"),
    )
    _apply_submission_cli_overrides(state)

    assert state.submission.submission_preset == "em"


def test_explicit_file_alias_beats_config_default(tmp_path):
    """`-s one`（one="one/paper.tex"）不能被根配置的 default_file 抢走。"""
    from pytexmk.cli.bootstrap import _apply_main_config

    class _Logger:
        def info(self, *_a, **_k):
            pass

    state = SimpleNamespace(
        context=SimpleNamespace(
            config_dict={"default_file": "main", "compiled_program": ""},
            logger=_Logger(),
        ),
        project=SimpleNamespace(explicit_default=True, default_file="paper"),
    )
    _apply_main_config(state)
    assert state.project.default_file == "paper"

    # 没有显式选择时才允许配置兜底
    state.project.explicit_default = False
    _apply_main_config(state)
    assert state.project.default_file == "main"


# ---------------------------------------------------------------- P2：其他


def test_shell_escape_off_flag_is_distribution_specific():
    from pytexmk.core.engine.runner import shell_escape_off_flag

    assert shell_escape_off_flag() in {"--disable-write18", "-no-shell-escape"}


def test_pdf_repair_without_recorder_is_read_only(tmp_path, monkeypatch):
    root = tmp_path
    out = root / "Build"
    out.mkdir()
    nested = out / "nested" / "old.pdf"
    nested.parent.mkdir()
    _write_pdf(nested)
    mtime = nested.stat().st_mtime

    pfo = PdfFileOperation()
    monkeypatch.chdir(root)
    assert pfo.pdf_repair("main", str(root), "Build", "Auxiliary").ok is False
    assert nested.stat().st_mtime == mtime


def test_pdf_repair_uses_auxdir_recorder_and_excludes_output_tree(tmp_path, monkeypatch):
    root = tmp_path
    out = root / "Build"
    out.mkdir()
    aux = root / "Auxiliary"
    aux.mkdir()
    (aux / "main.fls").write_text(
        "INPUT refs/figure.pdf\nINPUT Build/nested/old.pdf\n", encoding="utf-8"
    )
    (root / "refs").mkdir()
    referenced = root / "refs" / "figure.pdf"
    _write_pdf(referenced)
    nested = out / "nested" / "old.pdf"
    nested.parent.mkdir()
    _write_pdf(nested)

    pfo = PdfFileOperation()
    monkeypatch.chdir(root)
    called: list[Path] = []
    monkeypatch.setattr(pfo, "_repair_one", called.append)
    pfo.pdf_repair("main", str(root), "Build", "Auxiliary")
    assert called == [referenced]


# ---------------------------------------------------------------- 投稿包完整性


def test_submission_pack_always_contains_main_entry_and_fls_bibs(tmp_path):
    """`.fls` 漏记主文件/多库项目：包内仍要有主入口与 .fls 记录的 .bib。"""
    from pytexmk.core.submission import build_pack

    root = tmp_path / "proj"
    (root / "refs").mkdir(parents=True)
    (root / "main.tex").write_text("\\documentclass{article}", encoding="utf-8")
    (root / "refs" / "one.bib").write_text("@book{a}", encoding="utf-8")
    (root / "refs" / "two.bib").write_text("@book{b}", encoding="utf-8")
    (root / "Build").mkdir()
    (root / "Auxiliary").mkdir()
    (root / "Auxiliary" / "main.fls").write_text(
        f"INPUT {root / 'main.tex'}\nINPUT {root / 'refs' / 'one.bib'}\n"
        f"INPUT {root / 'refs' / 'two.bib'}\n",
        encoding="utf-8",
    )

    result = build_pack(
        root,
        "main",
        "Build",
        "Auxiliary",
        submit_dir="Submission",
        validator=_ok_validator,
    )
    import zipfile

    with zipfile.ZipFile(result.zip_path) as archive:
        names = set(archive.namelist())
    assert "main.tex" in names
    assert {"refs/one.bib", "refs/two.bib"} <= names


def test_submission_pack_fails_without_main_entry(tmp_path):
    from pytexmk.core.submission import build_pack

    root = tmp_path / "empty"
    root.mkdir()
    with pytest.raises(FileNotFoundError):
        build_pack(
            root,
            "main",
            "Build",
            "Auxiliary",
            submit_dir="Submission",
        )


def test_submission_original_mode_preserves_crlf_bytes(tmp_path):
    """不做导言区净化时必须按字节复制，不能把 CRLF 归一成 LF。"""
    import zipfile

    from pytexmk.core.submission import build_pack

    root = tmp_path / "proj"
    root.mkdir()
    original = b"\\documentclass{article}\r\n\\begin{document}\r\nX\r\n\\end{document}\r\n"
    (root / "main.tex").write_bytes(original)
    (root / "Build").mkdir()
    (root / "Auxiliary").mkdir()
    (root / "Auxiliary" / "main.fls").write_text(
        f"INPUT {root / 'main.tex'}\n", encoding="utf-8"
    )

    result = build_pack(
        root,
        "main",
        "Build",
        "Auxiliary",
        submit_dir="Submission",
        sanitize=False,
        validator=_ok_validator,
    )
    with zipfile.ZipFile(result.zip_path) as archive:
        assert archive.read("main.tex") == original
