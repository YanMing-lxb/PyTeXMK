"""批量编译子进程的日志尾部读取与 ANSI 清理。"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from collections import deque
from pathlib import Path

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TAIL_LIMIT = 16000


def _clean_output(text: str) -> str:
    return _ANSI_RE.sub("", text or "").replace("\r\n", "\n").replace("\r", "\n")


def tail_output(text: str, limit: int = 16000) -> str:
    """限制并发子进程回显长度，避免一次失败刷满终端。"""
    cleaned = _clean_output(text).rstrip()
    if len(cleaned) <= limit:
        return cleaned
    return "…（前文已截断）\n" + cleaned[-limit:]


def last_error_line(output: str) -> str:
    for line in reversed(_clean_output(output).splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


class _TailBuffer:
    """只保留最后 ``limit`` 个字符，避免并发批次把完整日志留在内存。

    读取线程按块追加；每块进入后立即裁掉头部超出上限的部分。这样即使单个
    子项目输出几十 MB，父进程的驻留字符串也不会超过上限（忽略最后一个块的
    临时大小）。
    """

    def __init__(self, limit: int = _TAIL_LIMIT) -> None:
        self._chunks: deque[str] = deque()
        self._size = 0
        self._limit = limit

    def append(self, text: str) -> None:
        if not text:
            return
        self._chunks.append(text)
        self._size += len(text)
        while self._size > self._limit and len(self._chunks) > 1:
            removed = self._chunks.popleft()
            self._size -= len(removed)
        if self._size > self._limit and self._chunks:
            self._chunks[0] = self._chunks[0][-self._limit :]
            self._size = self._limit

    def text(self) -> str:
        return "".join(self._chunks)


def _capture_tail(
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
    tail = _TailBuffer(limit)

    def _drain() -> None:
        stream = process.stdout
        if stream is None:
            return
        while True:
            chunk = stream.read(4096)
            if not chunk:
                return
            tail.append(chunk)

    reader = threading.Thread(target=_drain, name="pytexmk-batch-tail", daemon=True)
    reader.start()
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
        reader.join()
    return code, tail.text()


def tail_file(path: Path, limit: int = _TAIL_LIMIT) -> str:
    """从日志文件尾部读取最多 ``limit`` 个 UTF-8 字节。"""
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - limit))
            data = stream.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return text[-limit:]
