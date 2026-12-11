"""用例：``--watch`` 快照（每轮轮询都要跑，必须又快又准）。

优化把 ``rglob("*")`` 换成 ``os.scandir`` 递归并剪枝。剪枝错一点就会漏掉
“改了图/换了 bib”的触发条件，那是最难被用户理解的一类 bug（“我明明改了，
它就是不再编译”）。所以用例覆盖：收录范围、目录剪枝、目标产物排除、
相对键格式。
"""

from pytexmk.cli.cli_watch import _snapshot


def _tree(tmp_path):
    (tmp_path / "main.tex").write_text("x", encoding="utf-8")
    (tmp_path / "Chapters").mkdir()
    (tmp_path / "Chapters" / "intro.tex").write_text("x", encoding="utf-8")
    (tmp_path / "Pictures").mkdir()
    (tmp_path / "Pictures" / "fig.png").write_bytes(b"png")
    (tmp_path / "References").mkdir()
    (tmp_path / "References" / "ref.bib").write_text("@book{x}", encoding="utf-8")
    (tmp_path / ".pytexmkrc").write_text("", encoding="utf-8")
    # 生成目录：里面的 .tex/.pdf 不该被监控
    (tmp_path / "Build").mkdir()
    (tmp_path / "Build" / "main.pdf").write_bytes(b"%PDF")
    (tmp_path / "Build" / "stale.tex").write_text("x", encoding="utf-8")
    (tmp_path / "Auxiliary").mkdir()
    (tmp_path / "Auxiliary" / "main.aux").write_text("x", encoding="utf-8")
    # 隐藏目录同理
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "hook.tex").write_text("x", encoding="utf-8")
    # 无关后缀不收录
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")


def test_snapshot_collects_sources_and_dependencies(tmp_path):
    _tree(tmp_path)
    keys = set(_snapshot(tmp_path))
    assert keys == {"main.tex", "Chapters/intro.tex", "Pictures/fig.png", "References/ref.bib", ".pytexmkrc"}


def test_snapshot_prunes_generated_and_hidden_dirs(tmp_path):
    _tree(tmp_path)
    keys = set(_snapshot(tmp_path))
    assert not any(key.startswith(("Build/", "Auxiliary/", ".git/")) for key in keys)


def test_snapshot_reports_change_mtime_and_size(tmp_path):
    _tree(tmp_path)
    before = _snapshot(tmp_path)
    (tmp_path / "Chapters" / "intro.tex").write_text("xx", encoding="utf-8")
    after = _snapshot(tmp_path)
    assert after != before
    assert after["Chapters/intro.tex"] != before["Chapters/intro.tex"]


def test_snapshot_excludes_target_outputs(tmp_path):
    _tree(tmp_path)
    # 输出被搬到项目根（非 native 构建的常见形态）时必须排除
    pdf = tmp_path / "main.pdf"
    pdf.write_bytes(b"%PDF")
    assert "main.pdf" not in _snapshot(tmp_path, frozenset({pdf}))


def test_snapshot_keys_use_posix_separators(tmp_path):
    _tree(tmp_path)
    assert all("\\" not in key for key in _snapshot(tmp_path))


def test_snapshot_skips_other_subproject_dirs(tmp_path):
    """全子项目 watch：根项目快照不能把子项目文件算进来。"""
    _tree(tmp_path)
    keys = set(_snapshot(tmp_path, skip_dirs=frozenset({tmp_path / "Chapters"})))
    assert not any(key.startswith("Chapters/") for key in keys)
    assert "main.tex" in keys


def test_watch_all_compiles_each_target_then_exits_on_interrupt(tmp_path, monkeypatch, capsys):
    """``-ap -w``：首次编译根/子项目，进入轮询后 Ctrl+C 正常退出。"""
    from types import SimpleNamespace

    from pytexmk.cli import cli_batch, cli_watch, workflow

    (tmp_path / "main.tex").write_text(r"\documentclass{article}", encoding="utf-8")
    (tmp_path / "one").mkdir()
    (tmp_path / "one" / "main.tex").write_text(r"\documentclass{article}", encoding="utf-8")
    calls = []

    def fake_run(child):
        alias = child.subproject
        root = tmp_path / alias if alias else tmp_path
        calls.append(alias)
        child._batch_state = SimpleNamespace(
            context=SimpleNamespace(work_root=root),
            project=SimpleNamespace(
                output_name="main",
                auxdir="Auxiliary",
                outdir="Build",
            ),
            build=SimpleNamespace(native_build=True),
        )

    monkeypatch.setattr("pytexmk.cli.workflow.run_workflow", fake_run)
    monkeypatch.setattr(cli_watch.time, "sleep", lambda _seconds: (_ for _ in ()).throw(KeyboardInterrupt()))

    args = SimpleNamespace(
        verbose=False,
        jobs=1,
        watch=True,
        all_subprojects=True,
        document=None,
        subproject=None,
        pdflatex=False,
        xelatex=True,
        lualatex=False,
        draft=False,
        non_quiet=False,
        force_rebuild=False,
        clean=False,
        clean_out=False,
        clean_recursive=False,
        clean_recursive_out=False,
        extra_args=None,
        submission_pack=False,
        submission_preset=None,
    )
    cli_watch.watch_all_subprojects(
        args,
        [("主项目", None), ("one", "one")],
        None,
        tmp_path,
        runner=workflow.run_workflow,
        child_factory=cli_batch.make_child_args,
    )

    assert calls == [None, "one"]
    assert "已退出监视模式" in capsys.readouterr().out
