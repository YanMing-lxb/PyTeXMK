"""2026-12-12 审查修复的回归测试。

覆盖两份清单：

* A 类（可触发缺陷）：验证目录残留、子项目排除口径、索引工具 stderr、配置告警去重；
* B 类（稳健性）：PDF 摘要缓存上限、辅助文件边界启发式、管道读取器复用、
  死参数、正则收紧、日志尾部截断、摘要参数对齐、多键引用计数。
"""

import inspect
import logging
import threading
import zipfile
from pathlib import Path

import pytest

from pytexmk.cli.batch_io import tail_file
from pytexmk.core.delivery.integrity import (
    find_boundary_suspects,
    find_truncated_aux_files,
    repair_auxiliary_files,
)
from pytexmk.core.detection.cache_aux import DetectorAuxSnapshotMixin
from pytexmk.core.engine.runner import CompileLaTeX
from pytexmk.core.reporting import diagnostics, pytexlogs_config
from pytexmk.core.shared.signals import count_citations_content
from pytexmk.core.submission.model import EmValidation
from pytexmk.core.submission.pack_builder import SubmissionStager
from pytexmk.core.submission.verify import missing_files_from_log, run_validation
from pytexmk.core.tools.indextools import _detect_xindy_language
from pytexmk.io import pdf as pdf_tools
from pytexmk.io.pipe_pump import PipePump


@pytest.fixture(autouse=True)
def _clean_config_state():
    pytexlogs_config._reset_warning_state()
    yield
    pytexlogs_config._reset_warning_state()


# ── A1：验证目录必须清空后再解包 ────────────────────────────────────────


def test_run_validation_clears_stale_unpack_dir(tmp_path):
    candidate = tmp_path / "candidate.zip"
    with zipfile.ZipFile(candidate, "w") as zf:
        zf.writestr("main.tex", "\\documentclass{article}")

    unpack_parent = tmp_path / "unpack"
    stale = unpack_parent / "verify" / "stale.pdf"
    stale.parent.mkdir(parents=True)
    stale.write_text("上一轮验证的旧 PDF", encoding="utf-8")

    seen: dict[str, list[str]] = {}

    def validator(unpacked, project_name, engine, **options):
        seen["files"] = sorted(path.name for path in unpacked.iterdir())
        return EmValidation(ok=True, engine=engine)

    result = run_validation(
        validator,
        candidate,
        unpack_parent,
        "main",
        "xelatex",
        shell_escape=False,
        interaction=None,
        extra_args=None,
        max_extra=1,
        on_validation_start=None,
        on_validation_round=None,
    )

    assert result.ok
    assert seen["files"] == ["main.tex"]
    assert not stale.exists()


def test_run_validation_replaces_file_at_verify_path(tmp_path):
    """verify 位置被普通文件占用时也要能继续，而不是 rmtree 抛 NotADirectoryError。"""
    candidate = tmp_path / "candidate.zip"
    with zipfile.ZipFile(candidate, "w") as zf:
        zf.writestr("main.tex", "\\documentclass{article}")
    unpack_parent = tmp_path / "unpack"
    unpack_parent.mkdir()
    (unpack_parent / "verify").write_text("not a directory", encoding="utf-8")

    def validator(unpacked, project_name, engine, **options):
        assert (unpacked / "main.tex").is_file()
        return EmValidation(ok=True, engine=engine)

    result = run_validation(
        validator,
        candidate,
        unpack_parent,
        "main",
        "xelatex",
        shell_escape=False,
        interaction=None,
        extra_args=None,
        max_extra=1,
        on_validation_start=None,
        on_validation_round=None,
    )

    assert result.ok


def test_run_validation_falls_back_when_stale_dir_cannot_be_removed(tmp_path, monkeypatch):
    """上一轮 PDF 被占用导致 rmtree 失败时，必须换新目录，不能读旧证据。"""
    from pytexmk.core.submission import verify as verify_module

    candidate = tmp_path / "candidate.zip"
    with zipfile.ZipFile(candidate, "w") as zf:
        zf.writestr("main.tex", "\\documentclass{article}")
    unpack_parent = tmp_path / "unpack"
    stale = unpack_parent / "verify" / "stale.pdf"
    stale.parent.mkdir(parents=True)
    stale.write_text("旧 PDF", encoding="utf-8")

    original_rmtree = verify_module.shutil.rmtree

    def fail_verify_only(path, *args, **kwargs):
        if Path(path).name == "verify":
            return None
        return original_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(verify_module.shutil, "rmtree", fail_verify_only)
    fallback_dirs: list[Path] = []

    def validator(unpacked, project_name, engine, **options):
        fallback_dirs.append(unpacked)
        assert unpacked.name != "verify"
        assert not (unpacked / "stale.pdf").exists()
        assert (unpacked / "main.tex").is_file()
        return EmValidation(ok=True, engine=engine)

    result = run_validation(
        validator,
        candidate,
        unpack_parent,
        "main",
        "xelatex",
        shell_escape=False,
        interaction=None,
        extra_args=None,
        max_extra=1,
        on_validation_start=None,
        on_validation_round=None,
    )

    assert result.ok
    assert fallback_dirs and not fallback_dirs[0].exists()
    assert not list(unpack_parent.glob("verify-*"))


def test_run_validation_fallback_cleanup_failure_does_not_change_result(tmp_path, monkeypatch):
    """fallback 仍被占用、删不掉时，验证结果照常返回，只留下系统临时目录。"""
    from pytexmk.core.submission import verify as verify_module

    candidate = tmp_path / "candidate.zip"
    with zipfile.ZipFile(candidate, "w") as zf:
        zf.writestr("main.tex", "\\documentclass{article}")
    unpack_parent = tmp_path / "unpack"
    (unpack_parent / "verify").mkdir(parents=True)
    (unpack_parent / "verify" / "stale.pdf").write_text("旧 PDF", encoding="utf-8")

    original_rmtree = verify_module.shutil.rmtree

    def fail_all(path, *args, **kwargs):
        return None

    monkeypatch.setattr(verify_module.shutil, "rmtree", fail_all)
    fallback_dirs: list[Path] = []

    def validator(unpacked, project_name, engine, **options):
        fallback_dirs.append(unpacked)
        return EmValidation(ok=True, engine=engine)

    try:
        result = run_validation(
            validator,
            candidate,
            unpack_parent,
            "main",
            "xelatex",
            shell_escape=False,
            interaction=None,
            extra_args=None,
            max_extra=1,
            on_validation_start=None,
            on_validation_round=None,
        )
        assert result.ok
        assert fallback_dirs and fallback_dirs[0].exists()
    finally:
        for path in fallback_dirs:
            original_rmtree(path, ignore_errors=True)


# ── A2：子项目排除口径三处一致 ──────────────────────────────────────────


def test_scan_tool_inputs_prunes_subprojects(tmp_path, monkeypatch):
    from pytexmk.core.shared.deps import scan_tool_inputs

    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.bib").write_text("@misc{main,}", encoding="utf-8")
    aux = tmp_path / "Auxiliary"
    aux.mkdir()
    (aux / "generated.bib").write_text("@misc{aux,}", encoding="utf-8")

    sub = tmp_path / "Cover"
    sub.mkdir()
    (sub / ".pytexmkrc").write_text("", encoding="utf-8")
    (sub / "cover.bib").write_text("@misc{cover,}", encoding="utf-8")

    hidden = tmp_path / ".cache"
    hidden.mkdir()
    (hidden / "hidden.bib").write_text("@misc{hidden,}", encoding="utf-8")

    found = {path.name for path in scan_tool_inputs()}
    assert found == {"main.bib"}


def test_fallback_source_files_prunes_subprojects(tmp_path, monkeypatch):
    from pytexmk.core.shared.deps import _fallback_source_files

    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.tex").write_text("", encoding="utf-8")
    sub = tmp_path / "Review"
    sub.mkdir()
    (sub / ".pytexmkrc").write_text("", encoding="utf-8")
    (sub / "review.tex").write_text("", encoding="utf-8")

    found = {path.name for path in _fallback_source_files("main", "main", set())}
    assert "main.tex" in found
    assert "review.tex" not in found


def test_stage_bib_skips_subprojects_without_warning(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    referenced = root / "refs.bib"
    referenced.write_text("@misc{a,}", encoding="utf-8")

    sub = root / "Cover"
    sub.mkdir()
    (sub / ".pytexmkrc").write_text("", encoding="utf-8")
    (sub / "cover.bib").write_text("@misc{b,}", encoding="utf-8")

    stager = SubmissionStager(root=root, staging=root / "staging", sanitize=False)
    warnings: list[str] = []
    stager.stage_bib([referenced], warnings)

    assert (root / "staging" / "refs.bib").is_file()
    assert not (root / "staging" / "Cover").exists()
    assert warnings == []


# ── A3：索引工具失败时 stderr 必须进入失败面板 ─────────────────────────


def test_compile_index_failure_reports_stderr(tmp_path, monkeypatch):
    from pytexmk.base.errors import PyTeXMKError
    from pytexmk.core.tools.external_tools import ExternalToolRunner
    from pytexmk.io.process import SubprocessFailedError

    class _Output:
        def __init__(self):
            self.lines: list[str] = []

        def line(self, text, style="info"):
            self.lines.append(text)

        def stream_line(self, text, style="info"):
            self.lines.append(text)

    class _Msp:
        def run_command(self, *args, **kwargs):
            raise SubprocessFailedError(
                command=args[0],
                exit_code=1,
                stdout="stdout-only\n",
                stderr="stderr-detail: style file missing\n",
            )

    output = _Output()
    tools = ExternalToolRunner(
        msp_getter=_Msp,
        out_files=[],
        aux_files=[],
        non_quiet=True,
        native=False,
        auxdir=tmp_path,
        outdir=tmp_path,
        jobname="main",
        output=output,
        on_subprocess_failure=lambda *a, **k: None,
        logger=logging.getLogger("test.external_tools"),
    )

    with pytest.raises(PyTeXMKError):
        tools.compile_index(["makeindex", "main.idx"])

    rendered = "\n".join(output.lines)
    assert "stderr-detail" in rendered


# ── A4：配置缓存与按项目去重 ────────────────────────────────────────────


def _make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / ".git").mkdir()
    (root / "pytexlogs.toml").write_text("", encoding="utf-8")
    return root


def test_project_config_cache_hits_and_invalidates(tmp_path, monkeypatch):
    import pytexlogs
    from pytexlogs import Config, IgnoreSpec

    calls: list[dict] = []
    scans: list[Path] = []
    original_find = pytexlogs.find_config_file

    def counting_find(**kwargs):
        scans.append(kwargs.get("cwd"))
        return original_find(**kwargs)

    def fake_load(**kwargs):
        calls.append(kwargs)
        return Config(ignore=(IgnoreSpec(rule="keep"),), warnings=())

    monkeypatch.setattr(pytexlogs, "load_config", fake_load)
    monkeypatch.setattr(pytexlogs, "find_config_file", counting_find)
    root = _make_project(tmp_path / "proj")

    expected = {"ignore_specs": (IgnoreSpec(rule="keep"),)}
    assert pytexlogs_config.project_config_kwargs(root) == expected
    assert pytexlogs_config.project_config_kwargs(root) == expected
    assert len(calls) == 1
    assert len(scans) == 1

    config_file = root / "pytexlogs.toml"
    config_file.write_text("# changed\n", encoding="utf-8")
    assert pytexlogs_config.project_config_kwargs(root) == expected
    assert len(calls) == 2
    assert len(scans) == 2


def test_config_warnings_are_deduplicated_per_project(tmp_path, monkeypatch, caplog):
    import pytexlogs
    from pytexlogs import Config

    monkeypatch.setattr(
        pytexlogs,
        "load_config",
        lambda **kwargs: Config(warnings=("same warning",)),
    )
    first = _make_project(tmp_path / "first")
    second = _make_project(tmp_path / "second")

    with caplog.at_level(logging.WARNING, logger="pytexmk.core.reporting.pytexlogs_config"):
        pytexlogs_config.project_config_kwargs(first)
        pytexlogs_config.project_config_kwargs(first)
        pytexlogs_config.project_config_kwargs(second)

    messages = [record.getMessage() for record in caplog.records]
    assert messages.count("same warning") == 2


def test_project_config_cache_is_bounded(tmp_path, monkeypatch):
    import pytexlogs
    from pytexlogs import Config

    monkeypatch.setattr(
        pytexlogs,
        "load_config",
        lambda **kwargs: Config(),
    )
    for index in range(10):
        pytexlogs_config.project_config_kwargs(_make_project(tmp_path / f"p{index}"))

    assert len(pytexlogs_config._CONFIG_CACHE) <= pytexlogs_config._CACHE_LIMIT


def test_invalid_config_warns_only_once_per_project(tmp_path, monkeypatch, caplog):
    import pytexlogs

    calls: list[int] = []

    def broken_config(**kwargs):
        calls.append(1)
        raise pytexlogs.ConfigError("bad config")

    monkeypatch.setattr(pytexlogs, "load_config", broken_config)
    root = _make_project(tmp_path / "broken")

    with caplog.at_level(logging.WARNING, logger="pytexmk.core.reporting.pytexlogs_config"):
        assert pytexlogs_config.project_config_kwargs(root) == {}
        assert pytexlogs_config.project_config_kwargs(root) == {}

    assert caplog.text.count("项目配置非法") == 1
    assert len(calls) == 1


def test_generic_config_load_error_is_not_cached(tmp_path, monkeypatch, caplog):
    """瞬时 OSError 不缓存：下一次诊断还要重试，修好文件后立即生效。"""
    import pytexlogs

    calls: list[int] = []

    def flaky_config(**kwargs):
        calls.append(1)
        raise OSError("file temporarily locked")

    monkeypatch.setattr(pytexlogs, "load_config", flaky_config)
    root = _make_project(tmp_path / "flaky")

    with caplog.at_level(logging.ERROR, logger="pytexmk.core.reporting.pytexlogs_config"):
        assert pytexlogs_config.project_config_kwargs(root) == {}
        assert pytexlogs_config.project_config_kwargs(root) == {}

    assert len(calls) == 2
    assert caplog.text.count("项目配置加载异常") == 1


def test_engine_restores_draft_when_setup_raises(tmp_path, monkeypatch):
    """草稿改写中途抛异常（如 Ctrl+C）也必须走 restore，不能在源码里留 draft。"""
    from pytexmk.core.engine import engine as engine_module
    from pytexmk.core.shared.plan import BuildPlan

    source = tmp_path / "main.tex"
    source.write_text("\\documentclass{article}\n", encoding="utf-8")
    restored: list[bool] = []

    class FakeManager:
        def draft_model(self, *_args, **_kwargs):
            source.write_text("\\documentclass[draft]{article}\n", encoding="utf-8")
            raise RuntimeError("boom")

        def restore_draft(self):
            restored.append(True)
            text = source.read_text(encoding="utf-8")
            source.write_text(text.replace("[draft]", ""), encoding="utf-8")

    monkeypatch.setattr(engine_module, "MainFileOperation", FakeManager)
    monkeypatch.chdir(tmp_path)
    plan = BuildPlan(
        project_name="main",
        engine="XeLaTeX",
        out_files=("main.pdf",),
        aux_files=(),
        outdir="Build",
        auxdir="Auxiliary",
        non_quiet=False,
        draft=True,
        jobname="main",
    )

    with pytest.raises(RuntimeError):
        engine_module.run(plan)

    assert restored == [True]
    assert "[draft]" not in source.read_text(encoding="utf-8")


# ── B1：统一管道读取器 ──────────────────────────────────────────────────


def test_pipe_pump_reads_lines_closes_stream_and_signals_eof():
    class _Stream:
        def __init__(self, lines):
            self._lines = list(lines)
            self.closed = False

        def __iter__(self):
            return iter(self._lines)

        def close(self):
            self.closed = True

    stream = _Stream(["a\n", "b\n"])
    received: list[str] = []
    eof: list[bool] = []
    pump = PipePump(stream, received.append, name="test-pump", on_eof=lambda: eof.append(True))
    pump.start()
    pump.join(timeout=2)

    assert received == ["a\n", "b\n"]
    assert stream.closed
    assert eof == [True]


def test_pipe_pump_stop_suppresses_eof_callback():
    class _Stream:
        def __iter__(self):
            return iter(["line\n"])

        def close(self):
            pass

    eof: list[bool] = []
    pump = PipePump(_Stream(), lambda line: None, name="test-stop", on_eof=lambda: eof.append(True))
    pump.stop()
    pump.start()
    pump.join(timeout=2)

    assert eof == []


def test_tail_buffer_text_is_safe_while_reader_appends():
    """join 超时后读线程仍活着，主线程取尾部不能撞上 deque 并发改写。"""
    from pytexmk.cli.batch_io import _TailBuffer

    tail = _TailBuffer(limit=8)
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            tail.append("0123456789")

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    try:
        for _ in range(500):
            assert len(tail.text()) <= 8
    finally:
        stop.set()
        thread.join(timeout=2)


def test_queue_and_tail_policy_keep_the_same_line_order():
    """两条策略共用 PipePump 后，同一行序列必须得到同一文本。"""
    from pytexmk.io.stream_policy import EMPTY, QueuePolicy, TailPolicy

    class _Stream:
        def __init__(self, lines):
            self._lines = list(lines)

        def __iter__(self):
            return iter(self._lines)

        def close(self):
            pass

    lines = ["alpha\n", "beta\n", "gamma\n"]
    queue_policy = QueuePolicy(
        _Stream(lines), maxsize=8, poll_seconds=0.01
    )
    collected: list[str] = []
    try:
        while True:
            item = queue_policy.get(timeout=1)
            if item is None:
                break
            if item is not EMPTY:
                collected.append(item)
    finally:
        queue_policy.close()

    tail_policy = TailPolicy(_Stream(lines), limit=100, join_seconds=1)
    assert "".join(collected) == tail_policy.finish() == "alpha\nbeta\ngamma\n"


def test_probe_engine_reuses_result_until_path_changes(monkeypatch):
    """同一 PATH 下重复出包只探测一次；PATH 变化必须重新探测。"""
    import subprocess
    from types import SimpleNamespace

    from pytexmk.core.submission import verify as verify_module

    calls: list[list[str]] = []

    def fake_run(command, **_kwargs):
        calls.append(command)
        return SimpleNamespace(stdout="pdfTeX, Version 3.14\n", stderr="")

    verify_module._reset_probe_cache()
    monkeypatch.setattr(subprocess, "run", fake_run)
    try:
        monkeypatch.setenv("PATH", "C:/tex-a")
        first = verify_module._probe_engine("PdfLaTeX")
        second = verify_module._probe_engine("PdfLaTeX")
        assert first == second == ("pdfTeX, Version 3.14", first[1])
        assert len(calls) == 1

        monkeypatch.setenv("PATH", "C:/tex-b")
        verify_module._probe_engine("PdfLaTeX")
        assert len(calls) == 2
    finally:
        verify_module._reset_probe_cache()


# ── B2：PDF 检查缓存有上限（解析与缓存已统一到 io.pdf） ─────────────────


def test_pdf_inspect_cache_is_bounded(tmp_path):
    pdf_tools.clear_inspect_cache()
    try:
        for index in range(pdf_tools._INSPECT_CACHE_LIMIT + 8):
            target = tmp_path / f"doc{index}.pdf"
            target.write_bytes(b"not a real pdf")
            pdf_tools.inspect_pdf(target)
        assert len(pdf_tools._INSPECT_CACHE) == pdf_tools._INSPECT_CACHE_LIMIT
    finally:
        pdf_tools.clear_inspect_cache()


# ── B3：缓冲区边界只告警，不误删 ────────────────────────────────────────


def test_boundary_sized_file_is_suspect_but_never_deleted(tmp_path):
    suspect = tmp_path / "main.toc"
    suspect.write_text("a" * 4096, encoding="utf-8")

    assert find_truncated_aux_files([tmp_path], "main") == []
    assert find_boundary_suspects([tmp_path], "main") == [suspect]

    repaired = repair_auxiliary_files([tmp_path], "main")
    assert repaired == []
    assert suspect.is_file()


def test_unbalanced_aux_file_is_still_deleted(tmp_path):
    broken = tmp_path / "main.toc"
    broken.write_text("\\@writefile{toc}{\\contentsline {section}", encoding="utf-8")

    assert find_truncated_aux_files([tmp_path], "main") == [broken]
    assert repair_auxiliary_files([tmp_path], "main") == [broken]
    assert not broken.exists()


def test_repair_reads_each_aux_file_only_once(tmp_path, monkeypatch):
    """repair 一次遍历同时判定截断与边界可疑，不能把目录读两遍。"""
    from pytexmk.core.delivery import integrity

    (tmp_path / "main.toc").write_text("a" * 4096, encoding="utf-8")
    (tmp_path / "main.aux").write_text("\\relax\n", encoding="utf-8")
    (tmp_path / "main.out").write_text("{broken", encoding="utf-8")

    original = integrity._decode_for_check
    reads: dict[Path, int] = {}

    def counting(path):
        reads[path] = reads.get(path, 0) + 1
        return original(path)

    monkeypatch.setattr(integrity, "_decode_for_check", counting)
    repaired = integrity.repair_auxiliary_files([tmp_path], "main")

    assert repaired == [tmp_path / "main.out"]
    assert set(reads.values()) == {1}
    assert set(reads) == {tmp_path / "main.toc", tmp_path / "main.aux", tmp_path / "main.out"}


# ── B5：CompileLaTeX 不再保留死参数 ────────────────────────────────────


def test_compile_latex_has_no_unused_max_extra_args():
    assert "max_extra_args" not in inspect.signature(CompileLaTeX.__init__).parameters


# ── B6：\@input 正则不会跨条目吞并 ─────────────────────────────────────


def test_collect_citation_counter_splits_adjacent_includes(tmp_path, monkeypatch):
    from pytexmk.core.shared.signals import count_citations_content

    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.aux").write_text(
        "\\@input{chap1.aux}\\@input{app.aux}\n\\citation{root-key}\n",
        encoding="utf-8",
    )
    (tmp_path / "chap1.aux").write_text("\\citation{chap-key}\n", encoding="utf-8")
    (tmp_path / "app.aux").write_text("\\citation{app-key}\n", encoding="utf-8")

    class _Fake(DetectorAuxSnapshotMixin):
        jobname = "main"
        logger = logging.getLogger("test.cache_aux")

        def _locate(self, suffix):
            return tmp_path / f"main{suffix}"

        def _cached_text(self, path):
            return Path(path).read_text(encoding="utf-8")

        def _citations(self, path):
            return count_citations_content(Path(path).read_text(encoding="utf-8"))

        def _resolve_aux_include(self, name):
            return tmp_path / name

    counter = _Fake()._collect_citation_counter()

    assert set(counter) == {"main.aux", "chap1.aux", "app.aux"}
    assert counter["chap1.aux"] == {"chap-key": 1}
    assert counter["app.aux"] == {"app-key": 1}


# ── B7：xindy 语言识别 ─────────────────────────────────────────────────


def test_detect_xindy_language_supports_hyphenated_names():
    assert _detect_xindy_language("for `simplified-chinese'") == "simplified-chinese"
    assert (
        _detect_xindy_language("Setting default language to simplified-chinese.")
        == "simplified-chinese"
    )


def test_detect_xindy_language_keeps_diacritics():
    assert _detect_xindy_language("for `français'") == "français"
    assert (
        _detect_xindy_language("Setting default language to Español.")
        == "español"
    )
    # 分解写法：e + U+0301 也要完整保留，不能截成 "cafe"。
    assert _detect_xindy_language("for `cafe\u0301'") == "cafe\u0301"


def test_detect_xindy_language_defaults_and_ctex():
    assert _detect_xindy_language("") == "english"
    assert _detect_xindy_language("Package: ctex 2024/01/01") == "simplified-chinese"


def test_detect_xindy_language_prefers_babel_info_over_stray_for_lines():
    log = (
        "Package babel Info: Using the language definitions for `english'.\n"
        "Package something Info: a loop for `german' is documented.\n"
    )
    assert _detect_xindy_language(log) == "english"


# ── B8：含点文件名也要识别为缺失 ───────────────────────────────────────


def test_missing_files_from_log_keeps_dots_in_names():
    log = (
        "No file chap-1.rev.tex.\n"
        "! LaTeX Error: File `styles/extra.sty' not found.\n"
    )
    assert missing_files_from_log(log) == ["chap-1.rev.tex", "styles/extra.sty"]


# ── B9：日志尾部按行截断，不留下半个字符 ───────────────────────────────


def test_tail_file_drops_partial_first_line(tmp_path):
    log = tmp_path / "main.log"
    log.write_bytes("第一行内容\n第二行内容\n第三行内容\n".encode())

    tail = tail_file(log, limit=25)

    assert tail == "第三行内容\n"
    assert "\ufffd" not in tail


def test_tail_file_strips_partial_multibyte_prefix(tmp_path):
    log = tmp_path / "single-line.log"
    log.write_bytes(("prefix-" + "中文内容" * 10).encode())

    tail = tail_file(log, limit=13)

    assert tail
    assert "\ufffd" not in tail


def test_tail_file_keeps_line_starting_at_exact_boundary(tmp_path):
    log = tmp_path / "boundary.log"
    log.write_bytes(b"AAA\nBBB\n")

    assert tail_file(log, limit=4) == "BBB\n"


def test_tail_file_handles_crlf_split_between_cr_and_lf(tmp_path):
    log = tmp_path / "crlf.log"
    log.write_bytes(b"AAA\r\nBBB\r\n")

    # limit=6 时窗口从索引 4 的 \n 开始：不能把 \r 当行首后吐出空白首行。
    assert tail_file(log, limit=6) == "BBB\r\n"
    # limit=5 时窗口从索引 5 的 B 开始，本身就是完整行首。
    assert tail_file(log, limit=5) == "BBB\r\n"


def test_tail_file_keeps_cr_only_line_boundary(tmp_path):
    log = tmp_path / "cr.log"
    log.write_bytes(b"AAA\rBBB\r")

    assert tail_file(log, limit=4) == "BBB\r"


# ── B10：成功摘要与失败摘要参数对齐 ────────────────────────────────────


def test_analyze_summary_forwards_step_status_and_outputs(monkeypatch):
    captured: dict = {}

    def fake_pipeline(**kwargs):
        captured.update(kwargs)
        from pytexlogs import ParsedPipelineReport, PipelineMeta

        return ParsedPipelineReport(tool_results=[], pipeline=PipelineMeta())

    monkeypatch.setattr(diagnostics, "_run_pipeline", fake_pipeline)

    summary = diagnostics.analyze_summary(
        "main",
        ".",
        "main.tex",
        step_status={"biber": "failed"},
        captured_outputs={"biber": "ERROR - cannot find file"},
    )

    assert summary.jobname == "main"
    assert captured["step_status"] == {"biber": "failed"}
    assert captured["captured_outputs"] == {"biber": "ERROR - cannot find file"}


# ── B11：多键 \citation 拆分计数 ───────────────────────────────────────


def test_count_citations_splits_multi_key_entries():
    content = "\\citation{alpha,beta}\n\\citation{ alpha }\n\\abx@aux@cite{0}{gamma}\n"
    assert count_citations_content(content) == {"alpha": 2, "beta": 1, "gamma": 1}
