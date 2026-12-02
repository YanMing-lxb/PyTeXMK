"""用例：子进程输出批处理。

优化把“逐行 ``console.print``”改成“一次 rich 渲染多行”。风险有两处：
  * 行序或内容被改动（用户看到的日志必须原样）；
  * 安静模式（``display=False``）也跟着渲染（那会把日志刷到终端）。

用例用一个已经退出的假进程 + ``StringIO`` 同时守住这两条。
"""

import io
from types import SimpleNamespace

from pytexmk import subprocess_runner as sr


class _ExitedProc:
    """立刻判定为“已退出”的假进程，避免用例等宽限期。"""

    def poll(self):
        return 0

    def wait(self, timeout=None):
        return 0


def _runner(tmp_path):
    return sr.MySubProcess(str(tmp_path), str(tmp_path), "main", stream_output=True)


def test_batching_prints_all_lines_unchanged_with_few_calls(tmp_path, monkeypatch):
    printed: list[str] = []
    monkeypatch.setattr(sr, "console", SimpleNamespace(print=lambda *a, **k: printed.append(a[0] if a else "")))

    lines = [f"line {index}" for index in range(120)]
    stream = io.StringIO("\n".join(lines) + "\n")
    text, truncated = _runner(tmp_path)._drain_stream(
        _ExitedProc(), stream, "xelatex", display=True, heartbeat=False
    )

    assert text == "\n".join(lines) + "\n"
    assert truncated is False
    assert printed, "至少渲染一次"
    # 120 行合并后应当远少于 120 次渲染；行序与内容逐行对齐
    assert len(printed) < 20
    joined = "\n".join(printed).splitlines()
    assert joined == lines


def test_quiet_mode_renders_nothing(tmp_path, monkeypatch):
    printed: list[str] = []
    monkeypatch.setattr(sr, "console", SimpleNamespace(print=lambda *a, **k: printed.append(a[0] if a else "")))

    lines = [f"line {index}" for index in range(60)]
    text, _ = _runner(tmp_path)._drain_stream(
        _ExitedProc(), io.StringIO("\n".join(lines) + "\n"), "xelatex", display=False, heartbeat=False
    )

    assert printed == []
    assert text == "\n".join(lines) + "\n"


def test_crlf_lines_are_not_double_spaced(tmp_path, monkeypatch):
    printed: list[str] = []
    monkeypatch.setattr(sr, "console", SimpleNamespace(print=lambda *a, **k: printed.append(a[0] if a else "")))

    text, _ = _runner(tmp_path)._drain_stream(
        _ExitedProc(), io.StringIO("a\r\nb\r\n"), "xelatex", display=True, heartbeat=False
    )
    assert text == "a\r\nb\r\n"
    assert "\r" not in "\n".join(printed)
