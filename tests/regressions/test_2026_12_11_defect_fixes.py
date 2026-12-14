"""2026-12-11 缺陷审查后的回归：数据安全、路径边界与子进程生命周期。"""

from __future__ import annotations

import logging
import os
import signal
import sys
import time
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytexmk.base.errors import PyTeXMKError
from pytexmk.cli import build as build_module
from pytexmk.cli import cli_watch
from pytexmk.cli.batch_io import capture_tail
from pytexmk.core.project.draft import add_draft_option
from pytexmk.core.project.draft_lifecycle import DraftManager
from pytexmk.core.project.project import MainFileOperation
from pytexmk.core.project.subproject_scan import has_magic
from pytexmk.core.shared.deps import iter_tex_sources
from pytexmk.core.shared.plan import IndexOptions
from pytexmk.core.submission.em_rewrite import em_rewrite_tex
from pytexmk.io.file_ops import iter_matched_files

# --------------------------------------------------------------- 数据安全


def test_clean_scan_excludes_case_variant_aux_dirs(tmp_path, monkeypatch):
    """Windows 上 `Tests/`、`Docs/` 不能被 `-ca` 当成普通目录。"""
    for directory in ("Tests", "Docs", "normal"):
        (tmp_path / directory).mkdir()
        (tmp_path / directory / "x.aux").write_text("aux", encoding="utf-8")

    found = {
        path.relative_to(tmp_path).as_posix()
        for path in iter_matched_files(tmp_path, (r".*\.aux$",))
    }
    assert found == {"normal/x.aux"}


def test_mirror_source_subdirs_prepares_auxdir_for_include(tmp_path, monkeypatch):
    """原生构建在 auxdir 下预建源码子目录，供 ``\\include`` 写 partaux。

    TeX Live（Linux/macOS）不会自动创建 output-directory 下的子目录，
    ``\\include{chapters/ch2}`` 打开 ``.aux/chapters/ch2.aux`` 时目录缺失会报
    "I can't write on file"。
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "chapters").mkdir()
    (tmp_path / "chapters" / "ch2.tex").write_text("Ch2", encoding="utf-8")
    (tmp_path / "sections").mkdir()
    (tmp_path / "sections" / "sub.tex").write_text("Sub", encoding="utf-8")
    # 残留在 auxdir/outdir 内的 .tex 不应被再次镜像。
    auxdir = tmp_path / ".aux"
    auxdir.mkdir()
    (auxdir / "stale.tex").write_text("stale", encoding="utf-8")

    state = SimpleNamespace(
        project=SimpleNamespace(auxdir="./.aux/", outdir="./.build/"),
    )
    build_module._mirror_source_subdirs_to_auxdir(state)

    assert (auxdir / "chapters").is_dir()
    assert (auxdir / "sections").is_dir()
    assert not (auxdir / "chapters" / "stale.tex").exists()


def test_dependency_scan_skips_third_party_dirs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.tex").write_text("\\documentclass{article}", encoding="utf-8")
    for directory in ("node_modules/pkg", "vendor/pkg", "venv/lib"):
        (tmp_path / directory).mkdir(parents=True)
        (tmp_path / directory / "evil.tex").write_text(
            "\\immediate\\write18{echo bad}", encoding="utf-8"
        )

    sources = {
        path.resolve().relative_to(tmp_path.resolve()).as_posix()
        for path in iter_tex_sources("main")
    }
    assert "main.tex" in sources
    assert not any(source.endswith("evil.tex") for source in sources)


def test_draft_does_not_rewrite_comments_or_verbatim():
    text = (
        "%   \\documentclass{article}\n"
        "\\begin{verbatim}\n"
        "\\documentclass{article}\n"
        "\\end{verbatim}\n"
    )
    assert add_draft_option(text) == text


def test_draft_does_not_leave_marker_for_author_draft(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.tex").write_text(
        "\\documentclass[draft]{article}\n", encoding="utf-8"
    )
    aux = tmp_path / "Auxiliary"

    DraftManager().enable("main", aux)

    assert not (aux / ".pytexmk-draft").exists()


def test_draft_recover_rejects_source_outside_project(tmp_path, monkeypatch):
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    outside = tmp_path / "outside.tex"
    outside.write_text("\\documentclass[draft]{article}\n", encoding="utf-8")
    aux = project / "Auxiliary"
    aux.mkdir()
    (aux / ".pytexmk-draft").write_text(str(outside) + "\n", encoding="utf-8")

    DraftManager().recover(aux, "main")

    assert outside.read_text(encoding="utf-8") == "\\documentclass[draft]{article}\n"
    assert not (aux / ".pytexmk-draft").exists()


def test_subproject_has_magic_ignores_comment_and_verbatim(tmp_path):
    chapter = tmp_path / "chapter.tex"
    chapter.write_text(
        "% \\documentclass{article}\n"
        "\\begin{verbatim}\n"
        "\\begin{document}\n"
        "\\end{verbatim}\n"
        "\\section{Actual chapter}\n",
        encoding="utf-8",
    )
    assert has_magic(chapter) is False


# --------------------------------------------------------------- 路径与契约


@pytest.mark.parametrize("argument", ["missing/main", "missing/main.tex"])
def test_check_project_name_rejects_missing_subdirectory(tmp_path, monkeypatch, argument):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.tex").write_text("\\documentclass{article}", encoding="utf-8")

    with pytest.raises(PyTeXMKError):
        MainFileOperation().check_project_name(["main"], argument, ".tex")


def test_glossaries_tool_is_case_insensitive_at_runtime(tmp_path, monkeypatch):
    from pytexmk.cli.bootstrap import _apply_index_config

    state = SimpleNamespace(
        context=SimpleNamespace(
            config_dict={"index": {"glossaries_tool": "MakeGlossaries"}},
            logger=logging.getLogger(__name__),
        ),
        project=SimpleNamespace(index_options=IndexOptions()),
    )
    _apply_index_config(state)
    assert state.project.index_options.glossaries_tool == "makeglossaries"


def test_em_rewrite_does_not_replace_command_name(tmp_path):
    (tmp_path / "input.tex").write_text("\\section{x}", encoding="utf-8")
    rewritten = em_rewrite_tex(
        "\\input{input}\n",
        Path("main.tex"),
        {"input.tex": "input.tex"},
        tmp_path,
        [],
        {},
    )
    assert rewritten == "\\input{input.tex}\n"


def test_non_native_warning_runs_before_aux_move(monkeypatch):
    events: list[str] = []
    monkeypatch.setattr(
        build_module,
        "_warn_if_last_compile_interrupted",
        lambda _state: events.append("warn"),
    )
    mro = SimpleNamespace(
        move_specific_files=lambda *_args, **_kwargs: (events.append("move") or (0, 0, None))
    )
    state = SimpleNamespace(
        build=SimpleNamespace(native_build=False),
        project=SimpleNamespace(auxdir="Auxiliary", output_name="main"),
        tools=SimpleNamespace(mro=mro),
        stats=SimpleNamespace(runtime_dict={}),
    )

    build_module._prepare_project_state(state, SimpleNamespace(aux_files=[]))

    assert events == ["warn", "move"]


# --------------------------------------------------------------- 进程与 watch


def test_watch_loop_survives_oserror(tmp_path, monkeypatch):
    """项目目录消失（OSError）不能结束监视循环：本轮跳过、下一轮继续。"""
    monkeypatch.chdir(tmp_path)
    attempts: list[int] = []

    def runner(_args, **_kwargs):
        attempts.append(len(attempts) + 1)
        raise OSError("project disappeared")

    def interrupt(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_watch.time, "sleep", interrupt)
    cli_watch.watch_loop(SimpleNamespace(watch=True), runner=runner)
    # 循环确实跑过一轮（不是被异常直接掀翻），并且没有把异常抛给调用方。
    assert attempts == [1]


def test_capture_tail_does_not_wait_for_grandchild_holding_stdout(tmp_path):
    script = (
        "import subprocess, sys;"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(8)']);"
        "print('grandchild', p.pid, flush=True);"
        "print('parent-done', flush=True)"
    )
    started = time.monotonic()
    output = ""
    grandchild_pid: int | None = None
    try:
        code, output = capture_tail(
            [sys.executable, "-c", script], str(tmp_path), os.environ.copy()
        )
        elapsed = time.monotonic() - started
        for line in output.splitlines():
            if line.startswith("grandchild "):
                grandchild_pid = int(line.split()[1])
                break

        assert code == 0
        assert "parent-done" in output
        assert elapsed < 4.0, f"capture_tail 不应陪后台进程等满 8 秒（实测 {elapsed:.2f}s）"
    finally:
        if grandchild_pid is not None:
            with suppress(OSError, ProcessLookupError):
                os.kill(grandchild_pid, signal.SIGTERM)
