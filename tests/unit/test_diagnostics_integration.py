"""诊断集成回归：pytexlogs 项目配置窄契约、构建期引用跟踪开关、排查命令可执行性。

对应 0.6.6 接入（A1-② / A2 / A3-② / A4）：
- pytexlogs.toml 只共享 ignore 过滤，lang/width/max_entries 不伪装生效；
- 构建路径不跑引用跟踪（``-r`` 报告才是 refs diff 的消费者）；
- 页脚文案只由 pytexlogs 维护一份；
- pytexlogs 不在 PATH 时排查命令回退 ``python -m pytexlogs``。
"""

import sys
from pathlib import Path

import pytest
from pytexlogs import (
    Config,
    ConfigError,
    IgnoreSpec,
    ParsedPipelineReport,
    ParseError,
    PipelineMeta,
    ReportWriteResult,
)

from pytexmk.cli import diagnostics_view
from pytexmk.core.reporting import diagnostics, pytexlogs_config


@pytest.fixture(autouse=True)
def _reset_config_state():
    """配置警告与解析缓存按进程累计，用例之间必须隔离。"""
    pytexlogs_config._reset_warning_state()
    yield
    pytexlogs_config._reset_warning_state()


def _ok_report(**extra):
    return ParsedPipelineReport(
        jobname="main",
        root_file="main.tex",
        pipeline=PipelineMeta(log_available=True, diagnostics_complete=True, outcome="ok"),
        tool_results=[],
        **extra,
    )


# ---------------------------------------------------------------- A1-② 配置窄契约


def test_run_pipeline_injects_project_config(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    cfg = Config(
        ignore=(IgnoreSpec(rule="overfull_hbox"),),
        lang="en",
        width=60,
        max_entries=1,
    )
    monkeypatch.setattr(diagnostics, "hint_language", lambda: "zh")
    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", lambda **_: cfg)

    diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    # pipeline 消费字段经库 pipeline_kwargs() 归一；MK 显式语言优先于配置 lang。
    assert captured["ignore_specs"] == cfg.ignore_specs
    assert captured["language"] == "zh"
    assert captured["summary_width"] == 60
    assert captured["summary_max_entries"] == 1


def test_unsupported_config_fields_warn_once(monkeypatch, caplog):
    monkeypatch.setattr(
        "pytexlogs.load_config",
        lambda **_: Config(severity="warning", fail_on="error", max_warnings=5),
    )

    with caplog.at_level("WARNING"):
        pytexlogs_config.project_config_kwargs()
        pytexlogs_config.project_config_kwargs()

    assert caplog.text.count("不参与 PyTeXMK 构建摘要") == 1
    assert "fail_on, max_warnings, severity" in caplog.text


def test_run_pipeline_without_config_keeps_defaults(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", lambda **_: Config())

    diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    assert "ignore_specs" not in captured
    assert captured["language"] == diagnostics.hint_language()
    assert "summary_width" not in captured


def test_run_pipeline_config_parse_error_degrades(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    def broken_config(**_):
        raise ParseError("bad toml")

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", broken_config)

    result = diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    assert result is not None
    assert "ignore_specs" not in captured


def test_run_pipeline_config_error_type_degrades(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    def broken_config(**_):
        raise ConfigError("bad config")

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    monkeypatch.setattr("pytexlogs.load_config", broken_config)

    result = diagnostics._run_pipeline(jobname="main", auxdir="Build", root_file="main.tex")

    assert result is not None
    assert "ignore_specs" not in captured


# ------------------------------------------------- 配置不可读时不能静默降级


def test_run_pipeline_forwards_failure_context(monkeypatch):
    captured = {}

    def fake_run_pipeline(**kwargs):
        captured.update(kwargs)
        return _ok_report()

    monkeypatch.setattr("pytexlogs.run_pipeline", fake_run_pipeline)
    diagnostics._run_pipeline(
        jobname="main",
        auxdir="Build",
        root_file="main.tex",
        step_status={"biber": "failed"},
        captured_outputs={"biber": "ERROR - Cannot find file demo.bib\n"},
    )

    assert captured["step_status"] == {"biber": "failed"}
    assert captured["captured_outputs"] == {"biber": "ERROR - Cannot find file demo.bib\n"}


def test_analyze_failure_uses_captured_external_output(tmp_path):
    aux = tmp_path / "Auxiliary"
    aux.mkdir()

    summary = diagnostics.analyze_failure(
        "main",
        str(aux),
        "main.tex",
        step_status={"biber": "failed"},
        captured_outputs={"biber": "ERROR - Cannot find file demo.bib\n"},
    )

    assert summary.errors == 1
    assert summary.failure_entries
    assert summary.failure_entries[0].rule_id == "missing_bib"
    assert "demo.bib" in summary.failure_entries[0].text


def test_missing_config_api_detects_pyproject_section(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[tool.pytexlogs]\nlang = "en"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert pytexlogs_config.has_pytexlogs_config() is True


def test_missing_config_api_ignores_pyproject_without_section(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = \"demo\"\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert pytexlogs_config.has_pytexlogs_config() is False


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
    report_path = tmp_path / "main.pytexlogs-report.json"

    def fake_run_persisted(**kwargs):
        captured.update(kwargs)
        report = _ok_report()
        report.report_write = ReportWriteResult(
            attempted=True, path=str(report_path)
        )
        return report

    import pytexlogs

    monkeypatch.setattr(pytexlogs, "run_persisted_report", fake_run_persisted)
    path, reason = diagnostics.generate_report_from_latest_log(str(tmp_path), "main")

    assert reason is None
    assert Path(path) == report_path
    assert captured["include_references"] is True
    assert captured["write_report_file"] is True


def test_report_generation_write_failure_raises(monkeypatch, tmp_path):
    def fake_run_persisted(**kwargs):
        report = _ok_report()
        report.report_write = ReportWriteResult(
            attempted=True, path=None, error="disk full"
        )
        return report

    import pytexlogs

    monkeypatch.setattr(pytexlogs, "run_persisted_report", fake_run_persisted)

    with pytest.raises(diagnostics.ReportWriteError):
        diagnostics.generate_report_from_latest_log(str(tmp_path), "main")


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
    cmd = diagnostics_view._pytexlogs_command("check", "Build/main.log")
    assert cmd == "pytexlogs check Build/main.log"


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
