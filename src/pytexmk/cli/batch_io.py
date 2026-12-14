"""批量编译子进程的日志尾部读取与 ANSI 清理。"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from pytexmk.base.i18n import set_language
from pytexmk.io.stream_policy import TailBuffer, TailPolicy

_ = set_language("cli_workflow")

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TAIL_LIMIT = 16000
#: 子进程退出后，后台孙进程可能仍握着 stdout；读线程最多再等这么久。
_TAIL_JOIN_SECONDS = 2.0


def _clean_output(text: str) -> str:
    return _ANSI_RE.sub("", text or "").replace("\r\n", "\n").replace("\r", "\n")


def tail_output(text: str, limit: int = 16000) -> str:
    """限制并发子进程回显长度，避免一次失败刷满终端。"""
    cleaned = _clean_output(text).rstrip()
    if len(cleaned) <= limit:
        return cleaned
    return _("…（前文已截断）\n") + cleaned[-limit:]


def last_error_line(output: str) -> str:
    for line in reversed(_clean_output(output).splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


#: 兼容既有测试/调用方对私有名字的引用；实现已收敛到 io.stream_policy。
_TailBuffer = TailBuffer


def capture_tail(
    command: list[str],
    cwd: str,
    env: dict[str, str],
    *,
    limit: int = _TAIL_LIMIT,
) -> tuple[int, str]:
    """启动子进程并只保留 stdout 尾部；返回 ``(returncode, tail)``。"""
    process = subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    # 按行读而不是 read(4096)：后台孙进程持有写端时，固定大小 read 会等
    # 缓冲区填满或 EOF，导致父进程已经打印的尾部也拿不到。读取线程、EOF 后
    # 关闭读端与有界收尾统一由 TailPolicy / PipePump 负责。
    policy = (
        TailPolicy(
            process.stdout,
            limit=limit,
            join_seconds=_TAIL_JOIN_SECONDS,
            name="pytexmk-batch-tail",
        )
        if process.stdout is not None
        else None
    )
    tail = ""
    try:
        code = process.wait()
    except KeyboardInterrupt:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise
    finally:
        # 不能无限 join：子进程派生的后台进程可能继续握着 stdout，父进程已经
        # 退出时读线程会永久阻塞。TailPolicy.finish 内部有超时与 stop。
        if policy is not None:
            tail = policy.finish()
    return code, tail


def tail_file(path: Path, limit: int = _TAIL_LIMIT) -> str:
    """从日志文件尾部读取最多 ``limit`` 个 UTF-8 字节。"""
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            start = max(0, size - limit)
            # 多读前一个字节只是为了避免误删一条完整行：窗口正好落在行首时，
            # 首行是完整的；只有窗口从行中间切进来时才需要丢掉半行。
            stream.seek(max(0, start - 1))
            data = stream.read()
    except OSError:
        return ""
    if start > 0:
        prefix, data = data[:1], data[1:]
        if prefix == b"\r" and data.startswith(b"\n"):
            # 窗口正好落在 CRLF 的第二个字节（\n）上：前面的 \r 是上一行
            # 的行尾，不是 CR-only 的行首；跳过这个 \n，避免汇总首行空白。
            prefix, data = b"\n", data[1:]
    else:
        prefix = b""
    text = data.decode("utf-8", errors="replace")
    if size <= limit or start == 0 or prefix in (b"\n", b"\r"):
        return text
    # 从字节偏移切进来时，首行可能是半个多字节字符或半行；丢掉首个替换符与
    # 不完整行，保留完整的末尾行，避免汇总面板首行出现 ``�`` 或残句。
    if text.startswith("\ufffd"):
        text = text[1:]
    newline = text.find("\n")
    return text[newline + 1 :] if newline >= 0 else text
