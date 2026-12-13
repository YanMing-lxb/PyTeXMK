"""管道读取的消费策略：有界队列与尾缓冲。

``PipePump`` 只负责“逐行读、EOF 关闭、可停止”；读取之后怎么排队、怎么保留
尾部、什么时候停止等待，由本模块的两套策略承担。``io.process_stream`` 与
``cli.batch_io`` 不再各自维护一份队列 / deque 细节。
"""

from __future__ import annotations

import queue
import threading
from collections import deque

from pytexmk.io.pipe_pump import PipePump

#: ``QueuePolicy.get`` 在超时未取到行时的返回值；调用方用身份比较判断。
EMPTY = object()


class QueuePolicy:
    """有界队列消费：读线程可被停止，EOF 用 ``None`` 哨兵表示。"""

    def __init__(
        self,
        stream,
        *,
        maxsize: int,
        poll_seconds: float,
        name: str = "pytexmk-output",
        batch_max: int = 200,
    ) -> None:
        self.lines: queue.Queue[str | None] = queue.Queue(maxsize=maxsize)
        self.stop = threading.Event()
        self._poll_seconds = poll_seconds
        self._batch_max = batch_max
        self._pump = PipePump(
            stream,
            self._put,
            name=name,
            on_eof=lambda: self._put(None),
        ).start()

    def _put(self, item: str | None) -> None:
        # 主循环停止后不能再往队列里堆孙进程的后续输出；带超时的 put
        # 让读线程在 stop 置位后能退出，而不是永久卡在满队列上。
        while not self.stop.is_set():
            try:
                self.lines.put(item, timeout=self._poll_seconds)
                return
            except queue.Full:
                continue

    def get(self, timeout: float | None = None) -> str | None | object:
        """取一行；超时返回 ``EMPTY``，EOF 返回 ``None``。"""
        try:
            return self.lines.get(
                timeout=self._poll_seconds if timeout is None else timeout
            )
        except queue.Empty:
            return EMPTY

    def drain_batch(self, first: str) -> tuple[list[str], bool]:
        """取走队列里已排好的行；返回 ``(批, 批中是否出现 EOF)``。"""
        batch = [first]
        eof = False
        while len(batch) < self._batch_max:
            try:
                nxt = self.lines.get_nowait()
            except queue.Empty:
                break
            if nxt is None:
                eof = True
                break
            if nxt is not EMPTY:
                batch.append(nxt)
        return batch, eof

    def close(self) -> None:
        """通知读线程停止入队；阻塞中的 readline 由管道关闭自然解除。"""
        self.stop.set()


class TailBuffer:
    """只保留最后 ``limit`` 个字符，避免并发批次把完整日志留在内存。

    读取线程按块追加；每块进入后立即裁掉头部超出上限的部分。这样即使单个
    子项目输出几十 MB，父进程的驻留字符串也不会超过上限（忽略最后一个块的
    临时大小）。
    """

    def __init__(self, limit: int) -> None:
        self._chunks: deque[str] = deque()
        self._size = 0
        self._limit = limit
        # 读取线程 append 与主线程 text 可能并发：join 超时后孙进程仍握着
        # 管道，读线程还活着。deque 迭代期间被改写会抛 RuntimeError，这里
        # 用一把小锁保证快照一致。
        self._lock = threading.Lock()

    def append(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            if self._limit <= 0:
                self._chunks.clear()
                self._size = 0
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
        with self._lock:
            return "".join(self._chunks)


class TailPolicy:
    """尾日志捕获：启动读取线程，收尾时先有界 join，仍活着就 stop。"""

    def __init__(
        self,
        stream,
        *,
        limit: int,
        join_seconds: float,
        name: str = "pytexmk-batch-tail",
    ) -> None:
        self._buffer = TailBuffer(limit)
        self._join_seconds = join_seconds
        self._pump = PipePump(stream, self._buffer.append, name=name).start()

    def finish(self) -> str:
        """有界等待读线程，返回当前尾部文本；可安全调用一次。"""
        self._pump.join(timeout=self._join_seconds)
        if self._pump.is_alive:
            # 孙进程还握着写端：让读线程在下一行到达时直接退出，别再把
            # 内容追加到已经返回的尾部缓冲。
            self._pump.stop()
        return self._buffer.text()
