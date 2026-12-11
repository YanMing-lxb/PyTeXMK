"""2026-11-23 第二轮：产物、验证与诊断契约的回归测试。

覆盖报告里尚未落地、且能在纯 Python 层复现的行为：

* 明文 ``.synctex`` 的归档/清理/缓存识别；
* 辅助文件自愈不能把注释里的花括号当成截断；
* 关闭 reproducible 后 ZIP 真的使用源文件时间戳；
* ``--explain`` 与编译共用命令行覆盖，且不产生副作用。
"""

import logging
import os
import re
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytexmk.cli import bootstrap
from pytexmk.cli import build as cli_build
from pytexmk.cli import clean as cli_clean
from pytexmk.cli import inspect as cli_config
from pytexmk.cli.state import RunContext, WorkflowState
from pytexmk.core import delivery
from pytexmk.core.delivery import integrity as aux_repair
from pytexmk.core.submission.pack_builder import write_zip


def _workflow_state(**overrides) -> WorkflowState:
    state = WorkflowState(context=RunContext(args=SimpleNamespace(), logger=logging.getLogger("test")))
    state.project.project_name = "main"
    state.project.output_name = "main"
    state.project.outdir = "./Build/"
    state.project.auxdir = "./Auxiliary/"
    state.build.native_build = True
    state.build.synctex = True
    state.project.refresh_file_lists()
    for key, value in overrides.items():
        if key == "preview_after_compile":
            state.stats.preview_after_compile = value
        else:
            setattr(state, key, value)
    return state


# ---------------------------------------------------------------- SyncTeX sidecar


def test_plain_synctex_is_archived_like_gzip(tmp_path, monkeypatch, make_plan):
    """`-synctex=-1` 产出明文 sidecar：必须和 PDF 一起归档，不能留在辅助目录。"""
    monkeypatch.chdir(tmp_path)
    aux = tmp_path / "Auxiliary"
    build = tmp_path / "Build"
    aux.mkdir()
    build.mkdir()
    (aux / "main.pdf").write_bytes(b"%PDF-1.4\n")
    (aux / "main.synctex").write_text("SyncTeX Version:1\n", encoding="utf-8")

    state = _workflow_state()
    result = delivery.archive(make_plan(state))

    assert (build / "main.pdf").exists()
    assert (build / "main.synctex").exists()
    assert not (aux / "main.synctex").exists()
    assert result.moved >= 2


def test_plain_synctex_is_in_clean_patterns_and_output_list(tmp_path, monkeypatch):
    """`-ca` 与 `-C` 也必须同时认 `.synctex` 与 `.synctex.gz`。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "main.synctex").write_text("plain", encoding="utf-8")
    state = _workflow_state()
    assert "main.synctex" in state.project.out_files
    assert "main.synctex.gz" in state.project.out_files
    assert any(re.fullmatch(pattern, "main.synctex") for pattern in state.project.aux_regex_files)

    targets = cli_clean._recursive_clean_targets(  # noqa: SLF001
        SimpleNamespace(clean_recursive_out=False), state
    )
    assert Path("main.synctex") in targets


# ---------------------------------------------------------------- 辅助文件自愈


def test_aux_repair_ignores_braces_inside_tex_comments(tmp_path):
    """合法 `.bbl` 的模板注释 `% ... { ...` 不应被判成截断文件删除。"""
    bbl = tmp_path / "main.bbl"
    bbl.write_text(
        "% template note: { is a brace\n"
        "\\begin{thebibliography}{1}\n"
        "\\bibitem{key} Author. Title.\n"
        "\\end{thebibliography}\n",
        encoding="utf-8",
    )
    assert aux_repair.find_truncated_aux_files([tmp_path], "main") == []

    truncated = tmp_path / "other.bbl"
    truncated.write_text(
        "\\begin{thebibliography}{1}\n\\@writefile{toc}{\\contentsline {section}",
        encoding="utf-8",
    )
    assert aux_repair.find_truncated_aux_files([tmp_path], "other") == [truncated]


def test_brace_balance_understands_comments_and_escapes():
    assert aux_repair._brace_balance("50\\% {ok}") == 0  # type: ignore[attr-defined]
    assert aux_repair._brace_balance("50% {unbalanced") == 0  # type: ignore[attr-defined]
    assert aux_repair._brace_balance("a\\\\% {unbalanced") == 0  # type: ignore[attr-defined]
    assert aux_repair._brace_balance("\\@writefile{toc}{\\contentsline {section}") == 1  # type: ignore[attr-defined]


# ---------------------------------------------------------------- ZIP 时间戳


def test_zip_timestamp_switch_actually_changes_entries(tmp_path):
    staging = tmp_path / "staging"
    staging.mkdir()
    source = staging / "a.tex"
    source.write_text("body\n", encoding="utf-8")
    stamp = time.mktime((2020, 5, 6, 12, 0, 0, 0, 0, -1))
    os.utime(source, (stamp, stamp))

    fixed_zip = tmp_path / "fixed.zip"
    live_zip = tmp_path / "live.zip"
    write_zip(staging, ["a.tex"], fixed_zip, reproducible=True)
    write_zip(staging, ["a.tex"], live_zip, reproducible=False)

    with zipfile.ZipFile(fixed_zip) as archive:
        assert archive.infolist()[0].date_time == (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(live_zip) as archive:
        assert archive.infolist()[0].date_time == (2020, 5, 6, 12, 0, 0)

    fixed_again = tmp_path / "fixed-again.zip"
    write_zip(staging, ["a.tex"], fixed_again, reproducible=True)
    assert fixed_zip.read_bytes() == fixed_again.read_bytes()
    assert live_zip.read_bytes() != fixed_zip.read_bytes()


# ---------------------------------------------------------------- explain 计划


def test_explain_applies_cli_overrides_without_side_effects(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    build = tmp_path / "Build"
    build.mkdir()
    stale = build / "main.synctex.gz"
    stale.write_bytes(b"old")

    state = _workflow_state(preview_after_compile=True)
    state.build.interaction = "batchmode"  # 只来自 [build] interaction，命令行没有该开关
    args = SimpleNamespace(
        extra_args=["-pa=-8bit"],
        draft=False,
    )
    state.context.args = args
    cli_build.apply_effective_build_plan(args, state)  # noqa: SLF001
    assert stale.exists()  # --explain 不应顺手删旧 sidecar

    assert state.build.native_build is True
    assert state.build.synctex is True
    assert state.build.interaction == "batchmode"
    assert state.build.extra_args == ["-pa=-8bit"]
    assert state.stats.preview_after_compile is True

    cli_config.explain(state)
    out = capsys.readouterr().out
    assert "batchmode" in out
    assert "-pa=-8bit" in out
    # 面板路径相对项目根显示：Build/main.pdf，而不是 tmp 下的绝对路径
    pdf_rel = (Path(state.project.outdir) / "main.pdf").resolve().relative_to(Path.cwd()).as_posix()
    assert pdf_rel in out


def test_explain_does_not_open_pdf_for_pv(tmp_path, monkeypatch):
    """`--explain -pv FILE` 是只读解释，不能先把用户的 PDF 拉起来。"""
    state = _workflow_state()
    state.tools.pfo = SimpleNamespace(pdf_preview=lambda *_a: pytest.fail("不应预览"))
    state.context.args = SimpleNamespace(pdf_preview="main", document=None, explain=True)

    bootstrap._apply_pdf_preview(state)  # noqa: SLF001
