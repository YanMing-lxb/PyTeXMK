"""INV-4：退出码矩阵。

每个用例只钉两件事：**码值**与**末尾那句原因**。中间过程的文案由
``test_artifacts`` / ``test_cli_surface`` 负责，这里不重复。
"""

from __future__ import annotations


def _tail(text: str, lines: int = 3) -> str:
    rows = [row for row in text.strip().splitlines() if row.strip()]
    return "\n".join(rows[-lines:])


def test_exit_0_on_success(cli_engine):
    result = cli_engine.run()
    assert result.code == 0, _tail(result.text, 10)


def test_exit_1_when_no_main_file(cli_empty, golden):
    result = cli_empty.run()
    assert result.code == 1
    golden("exit_1_no_main.txt", cli_empty.normalize(result.text))


def test_exit_3_when_subproject_missing(cli, golden):
    result = cli.run("-s", "no-such-subproject")
    assert result.code == 3
    golden("exit_3_missing_subproject.txt", cli.normalize(result.text))


def test_exit_4_when_config_broken(cli, golden):
    cli.write(".pytexmkrc", "[compiled_program\nbroken = true\n")
    result = cli.run("-e")
    assert result.code == 4
    # 该分支会把 cwd 拼进长句、再被 rich 折行，逐字快照会被临时目录长度干扰。
    # 契约落点只有两件事：退出码 4 与末尾那句原因；中间文案由 explain/show_config 覆盖
    golden("exit_4_bad_config.txt", cli.normalize(_tail(result.text, 1)) + "\n")


def test_exit_5_when_compile_fails(cli_broken_engine, golden):
    result = cli_broken_engine.run()
    assert result.code == 5
    golden("exit_5_compile_failed.txt", cli_broken_engine.normalize(result.text))


def test_exit_9_when_report_unwritable(cli_engine, tmp_path):
    """``-r`` 写报告失败必须退 9（该码值不连续，历史上就是 9，不能改）。"""
    assert cli_engine.run().code == 0

    # 用同名目录占住 JSON 报告路径，制造写入失败，而不是打桩实现
    blocker = cli_engine.project / "Auxiliary" / "main.pytexlogs-report.json"
    blocker.mkdir()

    result = cli_engine.run("-r")
    assert result.code == 9, _tail(result.text, 12)
