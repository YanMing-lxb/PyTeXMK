"""诊断集成回归：pytexlogs 项目配置注入、构建期引用跟踪开关、排查命令可执行性。

对应 UX 评审批次 2（A1-② / A2 / A3-② / A4）：
- pytexlogs.toml 的 ignore/lang/width 必须与独立 CLI 一样作用于构建诊断；
- 构建路径不跑引用跟踪（``-r`` 报告才是 refs diff 的消费者）；
- 页脚文案只由 pytexlogs 维护一份；
- pytexlogs 不在 PATH 时排查命令回退 ``python -m pytexlogs``。
"""

import sys
import types

from pytexlogs import (
    Config,
    IgnoreSpec,
    ParsedPipelineReport,
    PipelineMeta,
    ReportWriteResult,
)

from pytexmk.cli import diagnostics_view
from pytexmk.core.reporting import diagnostics


def _ok_report(**extra):
    return ParsedPipelineReport(
        jobname="main",
        root_file="main.tex",
        pipeline=PipelineMeta(log_available=True, diagnostics_complete=True, outcome="ok"),
        tool_results=[],
        **extra,
    )


# ---------------------------------------------------------------- A1-② 配置注入


def test_run_pipeline_injects_project_config(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    cfg = Config(
        ignore=(IgnoreSpec(rule="overfull_hbox"),),
        lang="en",
        width=60,
    )
    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", lambda: cfg)

    diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    assert captured["ignore_specs"] == cfg.ignore
    assert captured["language"] == "en"
    assert captured["summary_width"] == 60


def test_run_pipeline_without_config_keeps_defaults(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", lambda: Config())

    diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    assert "ignore_specs" not in captured
    assert "language" not in captured
    assert "summary_width" not in captured


def test_run_pipeline_config_error_degrades(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    def broken_config():
        raise ValueError("bad toml")

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", broken_config)

    result = diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    assert result is not None
    assert "ignore_specs" not in captured


# ------------------------------------------------- 配置不可读时不能静默降级


def _simulate_old_pytexlogs(monkeypatch):
    """模拟 pytexlogs < 0.6.6：顶层没有 ``load_config``。"""
    monkeypatch.setattr(diagnostics, "_CONFIG_DEGRADED_REPORTED", False)
    monkeypatch.setitem(sys.modules, "pytexlogs", types.SimpleNamespace())


def test_missing_config_api_warns_once_when_project_has_config(tmp_path, monkeypatch, caplog):
    (tmp_path / "pytexlogs.toml").write_text("lang = \"en\"\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    _simulate_old_pytexlogs(monkeypatch)

    with caplog.at_level("WARNING"):
        diagnostics._project_config_kwargs()
        diagnostics._project_config_kwargs()

    assert caplog.text.count("当前 pytexlogs 版本不支持读取") == 1


def test_missing_config_api_is_silent_without_config(tmp_path, monkeypatch, caplog):
    monkeypatch.chdir(tmp_path)
    _simulate_old_pytexlogs(monkeypatch)

    with caplog.at_level("WARNING"):
        assert diagnostics._project_config_kwargs() == {}

    assert "不支持读取" not in caplog.text


def test_missing_config_api_detects_pyproject_section(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[tool.pytexlogs]\nlang = "en"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert diagnostics._has_pytexlogs_config() is True


def test_missing_config_api_ignores_pyproject_without_section(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = \"demo\"\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert diagnostics._has_pytexlogs_config() is False


# ---------------------------------------------------------------- A2 引用跟踪开关


def test_analyze_summary_skips_references(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    monkeypatch.setattr(diagnostics, "_run_pipeline", fake_run_pipeline)
    diagnostics.analyze_summary("main", "Build", "main.tex")
    assert captured["include_references"] is False


def test_analyze_failure_skips_references(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    monkeypatch.setattr(diagnostics, "_run_pipeline", fake_run_pipeline)
    diagnostics.analyze_failure("main", "Build", "main.tex")
    assert captured["include_references"] is False


def test_report_generation_keeps_references(monkeypatch, tmp_path):
    captured = {}
    report_path = tmp_path / "main.pytexmk-report.json"

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report(report_write=ReportWriteResult(attempted=True, path=str(report_path)))

    monkeypatch.setattr(diagnostics, "_run_pipeline", fake_run_pipeline)
    path, reason = diagnostics.generate_report_from_latest_log(str(tmp_path), "main")

    assert reason is None
    assert path == report_path
    assert captured["include_references"] is True


# ---------------------------------------------------------------- A3-② 页脚单一文案


def test_footer_english_comes_from_library(monkeypatch):
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "en")
    text = diagnostics_view._print_footer(has_errors=False)
    assert text.startswith("Next step: ")
    assert "Next: check the warnings above" not in text  # 本地硬编码副本已删除


def test_footer_chinese_comes_from_library(monkeypatch):
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")
    text = diagnostics_view._print_footer(has_errors=True)
    assert text.startswith("下一步：")


# ---------------------------------------------------------------- A4 排查命令


def test_command_uses_pytexlogs_when_on_path(monkeypatch):
    monkeypatch.setattr(diagnostics_view.shutil, "which", lambda name: "C:/tools/pytexlogs.exe")
    cmd = diagnostics_view._pytexlogs_command("check", "Build/main.log", "--open")
    assert cmd == "pytexlogs check Build/main.log --open"


def test_command_falls_back_to_module_without_path(monkeypatch):
    monkeypatch.setattr(diagnostics_view.shutil, "which", lambda name: None)
    monkeypatch.delattr(sys, "frozen", raising=False)
    cmd = diagnostics_view._pytexlogs_command("summary", "Build/main.log", "--max-entries", "0")
    expected_prefix = f"{diagnostics_view._quote_command_arg(sys.executable)} -m pytexlogs"
    assert cmd.startswith(expected_prefix)
    assert cmd.endswith("summary Build/main.log --max-entries 0")


def test_command_quotes_space_and_metachar_paths(monkeypatch):
    monkeypatch.setattr(diagnostics_view.shutil, "which", lambda name: "pytexlogs")
    cmd = diagnostics_view._pytexlogs_command("check", "C:/My Docs/a&b/main.log")
    assert '"C:/My Docs/a&b/main.log"' in cmd
