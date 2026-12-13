"""子进程启动失败（Popen 抛 OSError）时的错误装配。"""

from pytexmk.io.process import SubprocessFailedError


def test_launch_failed_builds_error_with_exit_code_minus_one():
    error = OSError(2, "系统找不到指定的文件")

    failed = SubprocessFailedError.launch_failed(["latexmk", "-xelatex"], "已有输出", error)

    assert failed.exit_code == -1
    assert failed.command == ["latexmk", "-xelatex"]
    assert failed.stdout == "已有输出"
    assert failed.stderr == str(error)
