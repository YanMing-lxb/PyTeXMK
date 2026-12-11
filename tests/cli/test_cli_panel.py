"""Curated 分段面板（``-ap`` 子项目 / ``-f -sp`` 编译段）的版式回归。

面板走独立 ``presenter`` 通道；这里断言三阶段分段、逐轮实时行、后处理段
日志路径与警告分组块的归位顺序。standalone 单独编译的横幅/摘要不在此覆盖。
"""

from types import SimpleNamespace

from pytexmk.cli.panel import CuratedPanel, is_curated


def _state(tmp_path, **overrides):
    state = SimpleNamespace(
        context=SimpleNamespace(work_root=tmp_path, root_cwd=tmp_path),
        project=SimpleNamespace(
            output_name="paper",
            compiled_program="LuaLaTeX",
            auxdir="Auxiliary",
        ),
        build=SimpleNamespace(synctex=True),
        stats=SimpleNamespace(
            last_summary=SimpleNamespace(available=True, warnings=3, typesetting=1, errors=0),
            warning_block="GROUP_LINE",
        ),
    )
    for key, value in overrides.items():
        setattr(state.stats, key, value)
    return state


def test_is_curated_recognizes_batch_child_and_submission():
    assert is_curated(SimpleNamespace(_batch_child=True))
    assert is_curated(SimpleNamespace(submission_pack=True))
    assert not is_curated(SimpleNamespace())


def test_preprocess_emits_path_main_file_and_engine(tmp_path, capsys):
    panel = CuratedPanel(_state(tmp_path), tmp_path)
    panel.preprocess()

    out = capsys.readouterr().out
    assert "开始预处理" in out
    assert "项目路径" in out
    assert "paper.tex" in out
    assert "LuaLaTeX" in out


def test_round_emits_live_success_line(tmp_path, capsys):
    panel = CuratedPanel(_state(tmp_path), tmp_path)
    panel.round(1, 2.4528)

    out = capsys.readouterr().out
    assert "运行 1 次 LuaLaTeX 成功" in out
    assert "2.4528s" in out


def test_postprocess_renders_counts_log_link_and_warning_block(tmp_path, capsys):
    aux = tmp_path / "Auxiliary"
    aux.mkdir()
    (aux / "paper.log").write_text("transcript", encoding="utf-8")

    state = _state(tmp_path, warning_block="GROUP_LINE\nfold-cmd")
    panel = CuratedPanel(state, tmp_path)
    panel.postprocess()

    out = capsys.readouterr().out
    assert "开始后处理" in out
    assert "归档文件" in out
    # 警告口径 = 警告 + 排版提示合计
    assert "警告问题" in out
    assert "4 个" in out
    assert "报错问题" in out
    assert "0 个" in out
    assert "Auxiliary/paper.log" in out

    # 警告分组块必须归位到“日志路径”下方，而不是排在面板前面。
    log_idx = out.index("日志路径")
    assert out.index("GROUP_LINE") > log_idx
    assert "fold-cmd" in out


def test_postprocess_falls_back_when_file_uri_import_fails(tmp_path, monkeypatch, capsys):
    """冻结包排除 urllib/socket 时，日志路径仍要显示而不是让编译进程崩溃。"""
    aux = tmp_path / "Auxiliary"
    aux.mkdir()
    (aux / "paper.log").write_text("transcript", encoding="utf-8")

    def _fail_as_uri(self):
        raise ImportError("socket unavailable")

    monkeypatch.setattr("pathlib.Path.as_uri", _fail_as_uri)
    CuratedPanel(_state(tmp_path), tmp_path).postprocess()

    out = capsys.readouterr().out
    assert "日志路径" in out
    assert "Auxiliary/paper.log" in out


def _latex_state(tmp_path):
    from pytexmk.core.shared.plan import DEFAULT_INDEX_OPTIONS

    return SimpleNamespace(
        context=SimpleNamespace(),
        project=SimpleNamespace(
            project_name="paper",
            compiled_program="LuaLaTeX",
            out_files=["paper.pdf"],
            aux_files=["paper.aux"],
            outdir=str(tmp_path / "Build"),
            auxdir=str(tmp_path / "Auxiliary"),
            non_quiet=False,
            output_name="paper",
            index_options=DEFAULT_INDEX_OPTIONS,
        ),
        build=SimpleNamespace(
            shell_escape="true",
            synctex=True,
            native_build=False,
            extra_args=None,
            interaction=None,
            max_extra_compilations=8,
        ),
        stats=SimpleNamespace(runtime_dict={}, round_callback=None),
    )


def test_run_latex_quiet_for_curated_subprocess(tmp_path, monkeypatch):
    """``-f -sp`` 编译段与 ``-ap`` 批次子项同口径静默内部横幅；普通编译不静默。"""
    from pytexmk.cli import build as cli_build

    captured: dict = {}

    def fake_run(plan, **kwargs):
        captured["quiet"] = plan.quiet
        captured.update(kwargs)
        return SimpleNamespace(runtime={})

    monkeypatch.setattr("pytexmk.core.engine.run", fake_run)
    state = _latex_state(tmp_path)

    args = SimpleNamespace(draft=False, submission_pack=False, _batch_child=False)
    cli_build._run_latex(cli_build._build_plan(state, args), state)
    assert captured["quiet"] is False

    args = SimpleNamespace(draft=False, submission_pack=True, _batch_child=False)
    cli_build._run_latex(cli_build._build_plan(state, args), state)
    assert captured["quiet"] is True

    args = SimpleNamespace(draft=False, submission_pack=False, _batch_child=True)
    cli_build._run_latex(cli_build._build_plan(state, args), state)
    assert captured["quiet"] is True
