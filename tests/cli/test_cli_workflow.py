"""``run_workflow`` 的阶段顺序与提前返回。

编译主流程按“早退出 → 批量 → watch → 清理 → 报告 → explain → 编译”分派。
顺序错了会出现“清理把 explain 抢走”“-ap 继承 watch 卡死”这类问题，而单测
各子模块都发现不了。这里用替身记录调用序列，断言只走一条分支。
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from pytexmk.cli import cli_report, workflow
from pytexmk.cli import inspect as cli_config


def _args(**overrides):
    values = {
        "verbose": False,
        "all_subprojects": False,
        "watch": False,
        "clean": False,
        "clean_out": False,
        "clean_recursive": False,
        "clean_recursive_out": False,
        "explain": False,
        "report": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def wired(monkeypatch):
    """把所有阶段替换成记录器，返回 (calls, state)。"""
    calls: list[str] = []
    state = SimpleNamespace(
        project=SimpleNamespace(project_name="main"),
        context=SimpleNamespace(),
    )

    monkeypatch.setattr(workflow, "console", SimpleNamespace(print=lambda *a, **k: None))
    monkeypatch.setattr(workflow, "setup_logger", lambda verbose: SimpleNamespace())
    monkeypatch.setattr(workflow, "ConfigParser", lambda: SimpleNamespace())
    monkeypatch.setattr(
        workflow.cli_early, "handle", lambda args, cp, logger: calls.append("early")
    )
    monkeypatch.setattr(
        workflow.cli_batch,
        "run_all_subprojects",
        lambda *args, **kwargs: calls.append("all"),
    )
    monkeypatch.setattr(
        workflow.bootstrap,
        "bootstrap",
        lambda args, cp, logger: calls.append("build") or state,
    )
    monkeypatch.setattr(
        workflow.bootstrap,
        "resolve_target",
        lambda a, s, **kwargs: calls.append("resolve_target"),
    )
    monkeypatch.setattr(
        workflow.bootstrap, "resolve_clean_target", lambda a, s: calls.append("resolve_clean")
    )
    monkeypatch.setattr(
        workflow.bootstrap, "apply_magic_comments", lambda s: calls.append("magic")
    )
    monkeypatch.setattr(workflow.cli_clean, "clean_main", lambda a, s: calls.append("clean_main"))
    monkeypatch.setattr(
        workflow.cli_clean, "clean_recursive", lambda a, s: calls.append("clean_recursive")
    )
    monkeypatch.setattr(
        workflow.cli_build, "run", lambda a, s, **kwargs: calls.append("run")
    )
    monkeypatch.setattr(workflow.cli_build, "finalize", lambda s: calls.append("finalize"))
    monkeypatch.setattr(
        workflow.cli_build,
        "apply_effective_build_plan",
        lambda a, s: calls.append("build_plan"),
    )
    monkeypatch.setattr(cli_report, "handle", lambda s: calls.append("report"))
    monkeypatch.setattr(cli_config, "explain", lambda s: calls.append("explain"))
    return calls, state


def test_plain_build_order(wired):
    calls, _ = wired
    workflow.run_workflow(_args())
    assert calls == ["early", "build", "resolve_target", "magic", "run", "finalize"]


def test_all_subprojects_returns_before_context(wired):
    calls, _ = wired
    workflow.run_workflow(_args(all_subprojects=True))
    assert calls == ["early", "all"]


def test_watch_returns_before_context(wired, monkeypatch):
    calls, _ = wired
    import pytexmk.cli.cli_watch as cli_watch

    monkeypatch.setattr(cli_watch, "watch_loop", lambda a, **k: calls.append("watch"))
    workflow.run_workflow(_args(watch=True))
    assert calls == ["early", "watch"]


def test_clean_main_exits_before_compile(wired):
    """``-c/-C`` 清理完成即退出，不再二次解析主文件、编译或收尾预览。"""
    calls, _ = wired
    workflow.run_workflow(_args(clean=True))
    assert calls == [
        "early",
        "build",
        "resolve_target",
        "magic",
        "clean_main",
    ]


def test_clean_recursive_exits_before_compile(wired):
    calls, _ = wired
    workflow.run_workflow(_args(clean_recursive=True))
    assert calls == [
        "early",
        "build",
        "resolve_clean",
        "magic",
        "clean_recursive",
    ]


def test_clean_recursive_out_exits_before_compile(wired):
    """``-Ca`` 同为递归清理：走不阻断的 resolve_clean，清理完直接退出。"""
    calls, _ = wired
    workflow.run_workflow(_args(clean_recursive_out=True))
    assert calls == [
        "early",
        "build",
        "resolve_clean",
        "magic",
        "clean_recursive",
    ]


def test_report_stops_before_compile(wired):
    calls, _ = wired
    workflow.run_workflow(_args(report=True))
    assert calls == ["early", "build", "resolve_target", "magic", "report"]


def test_explain_with_clean_still_explains_instead_of_cleaning(wired):
    calls, _ = wired
    workflow.run_workflow(_args(clean=True, explain=True))
    assert calls == ["early", "build", "resolve_target", "magic", "build_plan", "explain"]


def test_no_project_name_skips_run_but_finalizes(wired):
    calls, state = wired
    state.project.project_name = None
    workflow.run_workflow(_args())
    assert calls == ["early", "build", "resolve_target", "magic", "finalize"]


def test_all_subprojects_panel_groups_steps_and_failure(tmp_path, monkeypatch, capsys):
    """``-ap``：子项目条幅按 预处理/编译/后处理 三阶段分步，失败项进 ``+-- [失败]`` 块。"""
    from pytexmk.base import exit as lifecycle
    from pytexmk.config import ConfigParser

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".pytexmkrc").write_text(
        '[subprojects]\none = "one/paper.tex"\ntwo = "two/paper.tex"\n',
        encoding="utf-8",
    )
    cp = ConfigParser()
    cp.user_config_path = tmp_path / "user.toml"

    (tmp_path / "main.tex").write_text(r"\documentclass{article}", encoding="utf-8")
    calls = []
    outcomes = iter([None, None, SystemExit(1)])

    def fake_run(sub_args):
        calls.append(sub_args.subproject)
        outcome = next(outcomes)
        if outcome is not None:
            raise outcome

    monkeypatch.setattr(workflow, "run_workflow", fake_run)
    monkeypatch.setattr(
        lifecycle, "exit_pytexmk", lambda code=0: (_ for _ in ()).throw(SystemExit(code))
    )

    args = SimpleNamespace(
        watch=False, subproject=None, all_subprojects=True, document=None
    )
    logger = SimpleNamespace(exception=lambda *_a: None, error=lambda *_a: None)

    with pytest.raises(SystemExit):
        workflow.cli_batch.run_all_subprojects(args, cp, logger, runner=workflow.run_workflow)

    out = capsys.readouterr().out
    assert calls == [None, "one", "two"]
    assert "开始批量编译 · 3 项" in out
    assert "PyTeXMK 批量编译汇总" in out
    assert "PyTeXMK 运行时长:" in out
    assert "总用时" not in out
    assert "+-- [失败]" in out
    assert "two" in out


def test_all_subprojects_panel_backfills_state(tmp_path, monkeypatch, capsys):
    """批量编译保留实时面板的主文件、逐轮耗时和诊断计数。"""
    from pytexmk.base import exit as lifecycle
    from pytexmk.cli.panel import CuratedPanel
    from pytexmk.config import ConfigParser

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".pytexmkrc").write_text(
        '[subprojects]\none = { path = "one", main = "paper" }\n',
        encoding="utf-8",
    )
    cp = ConfigParser()
    cp.user_config_path = tmp_path / "user.toml"

    fake_summary = SimpleNamespace(warnings=3, typesetting=0, errors=0, available=True)
    fake_state = SimpleNamespace(
        context=SimpleNamespace(work_root=tmp_path / "one"),
        project=SimpleNamespace(
            output_name="paper",
            compiled_program="LuaLaTeX",
            auxdir="Auxiliary",
        ),
        build=SimpleNamespace(synctex=True),
        stats=SimpleNamespace(
            runtime_dict={
                "latex_1": 2.4528,
                "latex_2": 2.3232,
                "latex_after_pythontex": 0.1,
            },
            last_summary=fake_summary,
            warning_block="",
        ),
    )

    def fake_run(sub_args):
        panel = CuratedPanel(fake_state, tmp_path)
        panel.preprocess()
        panel.compile_header()
        panel.round(1, 2.4528)
        panel.round(2, 2.3232)
        panel.postprocess()

    monkeypatch.setattr(workflow, "run_workflow", fake_run)
    monkeypatch.setattr(
        lifecycle, "exit_pytexmk", lambda code=0: (_ for _ in ()).throw(SystemExit(code))
    )

    args = SimpleNamespace(
        watch=False, subproject=None, all_subprojects=True, document=None
    )
    logger = SimpleNamespace(exception=lambda *_a: None, error=lambda *_a: None)

    with pytest.raises(SystemExit):
        workflow.cli_batch.run_all_subprojects(args, cp, logger, runner=workflow.run_workflow)

    out = capsys.readouterr().out
    assert "项目路径" in out
    assert "one" in out
    assert "{'path'" not in out
    assert "主文件名" in out
    assert "paper.tex" in out
    assert "编译程序" in out
    assert "LuaLaTeX" in out
    assert "警告问题" in out
    assert "3 个" in out
    assert "报错问题" in out
    assert "运行 1 次 LuaLaTeX 成功" in out
    assert "2.4528s" in out
    assert "运行 2 次 LuaLaTeX 成功" in out
    # pythontex 派生键不计入逐轮行
    assert "0.1000s" not in out


def test_all_subprojects_suppress_child_chatter_by_default(tmp_path, monkeypatch, capsys):
    """``-ap`` 默认收拢子流程回显；``-vb`` 恢复完整命令/逐轮回显。"""
    from pytexmk.base import exit as lifecycle
    from pytexmk.base.console import console
    from pytexmk.config import ConfigParser

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".pytexmkrc").write_text('[subprojects]\none = "one"\n', encoding="utf-8")
    cp = ConfigParser()
    cp.user_config_path = tmp_path / "user.toml"

    def fake_run(sub_args):
        console.print("CHATTER_LINE")

    monkeypatch.setattr(workflow, "run_workflow", fake_run)
    monkeypatch.setattr(
        lifecycle, "exit_pytexmk", lambda code=0: (_ for _ in ()).throw(SystemExit(code))
    )

    def _args(verbose: bool):
        return SimpleNamespace(
            watch=False, subproject=None, all_subprojects=True, document=None,
            verbose=verbose,
        )

    logger = SimpleNamespace(exception=lambda *_a: None, error=lambda *_a: None)

    with pytest.raises(SystemExit):
        workflow.cli_batch.run_all_subprojects(
            _args(False), cp, logger, runner=workflow.run_workflow
        )
    assert "CHATTER_LINE" not in capsys.readouterr().out

    with pytest.raises(SystemExit):
        workflow.cli_batch.run_all_subprojects(
            _args(True), cp, logger, runner=workflow.run_workflow
        )
    assert "CHATTER_LINE" in capsys.readouterr().out


def test_before_build_hook_runs_before_dispatch(wired):
    calls, _ = wired

    def hook(state):
        calls.append("hook")

    workflow.run_workflow(_args(), before_build=hook)
    assert calls == ["early", "build", "resolve_target", "magic", "hook", "run", "finalize"]


# ------------------------------------------------------------------ -sp 分派

def _run_args(**overrides):
    values = {
        "pdf_repair": None,
        "submission_pack": True,
        "force_rebuild": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _pack_state():
    return SimpleNamespace(
        project=SimpleNamespace(project_name="", compiled_program=""),
        submission=SimpleNamespace(submission_preset="default"),
    )


@pytest.fixture
def pack_spy(monkeypatch):
    from pytexmk.cli import build as cli_build

    calls: list[str] = []
    monkeypatch.setattr(
        cli_build, "_compile", lambda a, s, **kwargs: calls.append("compile") or True
    )
    monkeypatch.setattr(
        cli_build, "run_submission_pack", lambda a, s: calls.append("pack")
    )
    return calls


def test_sp_alone_packs_without_entering_compile(pack_spy):
    """``-sp`` 单独使用时只打包：不预处理、不预检、不汇总警告。"""
    from pytexmk.cli import build as cli_build

    cli_build.run(_run_args(), _pack_state())
    assert pack_spy == ["pack"]


def test_sp_with_force_compiles_then_packs(pack_spy):
    """``-f -sp`` 明确要求重编：先编译再打包。"""
    from pytexmk.cli import build as cli_build

    cli_build.run(_run_args(force_rebuild=True), _pack_state())
    assert pack_spy == ["compile", "pack"]


def test_sp_compile_chatter_suppressed_by_default(monkeypatch, capsys):
    """``-sp`` 编译流水账默认隐藏；``-vb`` 恢复回显。"""
    from pytexmk.base.console import console
    from pytexmk.cli import build as cli_build

    calls: list[str] = []

    def fake_compile(a, s, **kwargs):
        console.print("SP_CHATTER")
        calls.append("compile")
        return True

    monkeypatch.setattr(cli_build, "_compile", fake_compile)
    monkeypatch.setattr(cli_build, "run_submission_pack", lambda a, s: calls.append("pack"))

    base = dict(pdf_repair=None, submission_pack=True, force_rebuild=True)

    cli_build.run(SimpleNamespace(**base, verbose=False), _pack_state())
    assert calls == ["compile", "pack"]
    assert "SP_CHATTER" not in capsys.readouterr().out

    cli_build.run(SimpleNamespace(**base, verbose=True), _pack_state())
    assert "SP_CHATTER" in capsys.readouterr().out


def test_parallel_batch_uses_child_processes(monkeypatch, capsys):
    """``--jobs > 1`` 必须走独立进程，不再在父进程逐个调 run_workflow。"""
    from types import SimpleNamespace

    from pytexmk.cli import cli_batch, workflow

    calls: list[str] = []

    def fake_run_child(name, child, cwd):
        calls.append(child.subproject)
        return cli_batch.BatchResult(name=name, ok=True, elapsed=0.1, code=0)

    class FakeWorkerPool:
        def __init__(self, jobs, logger):
            self.jobs = jobs

        def task_log_path(self, index):
            return Path(f"task-{index}.log")

        def iter_results(self, tasks):
            for task in tasks:
                yield task["index"], fake_run_child(task["name"], task["child"], task["cwd"])

        def close(self):
            pass

    monkeypatch.setattr(
        cli_batch,
        "_batch_targets",
        lambda args, cp, root: ([("one", "one"), ("two", "two")], None),
    )
    monkeypatch.setattr(cli_batch, "BatchWorkerPool", FakeWorkerPool)
    monkeypatch.setattr(
        "pytexmk.base.exit.exit_pytexmk",
        lambda code=0: (_ for _ in ()).throw(SystemExit(code)),
    )

    args = SimpleNamespace(
        jobs=2,
        verbose=False,
        watch=False,
        all_subprojects=True,
        document=None,
        xelatex=True,
        pdflatex=False,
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
        subproject=None,
    )
    logger = SimpleNamespace(exception=lambda *_a: None, error=lambda *_a: None)

    with pytest.raises(SystemExit):
        workflow.cli_batch.run_all_subprojects(
            args,
            SimpleNamespace(),
            logger,
            runner=workflow.run_workflow,
        )

    assert calls == ["one", "two"]
    assert "并发 2" in capsys.readouterr().out
