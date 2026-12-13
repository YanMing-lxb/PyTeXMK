"""文本管道读取线程的唯一实现。

编译输出（``io.process_stream``）和批量尾日志（``cli.batch_io``）都需要同一套
骨架：守护线程逐行读管道、读到 EOF 关闭读端、主线程可以随时放手不再等待。
这两处过去各写一份，EOF 语义和关闭职责很容易只改一边；这里收敛成一个泵。
"""

from __future__ import annotations

import threading
from collections.abc import Callable


class PipePump:
    """在守护线程里逐行读取文本管道，逐行交给 ``sink``。

    - ``sink`` 在读取线程内执行，允许阻塞；调用方用它实现背压（队列满时停读）。
    - EOF 或读异常后先关闭流，再调用一次 ``on_eof``（若提供）。
    - ``stop()`` 只置位，不强行打断阻塞中的 ``readline``：读取线程在下一行到达
      或下一次 ``sink`` 返回后退出。调用方应通过关闭管道/终止进程收尾。
    - ``join()`` 有超时上限，绝不无限等——子进程派生的孙进程可能一直握着写端。
    """

    def __init__(
        self,
        stream,
        sink: Callable[[str], None],
        *,
        name: str,
        on_eof: Callable[[], None] | None = None,
    ) -> None:
        self._stream = stream
        self._sink = sink
        self._on_eof = on_eof
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)

    def start(self) -> PipePump:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stopped.set()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    @property
    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def _run(self) -> None:
        try:
            for line in self._stream:
                if self._stopped.is_set():
                    break
                self._sink(line)
        except (OSError, ValueError):
            # 进程被终止 / 管道被关：当作 EOF，不把异常抛到线程外面。
            pass
        finally:
            stream, self._stream = self._stream, None
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
            if self._on_eof is not None and not self._stopped.is_set():
                self._on_eof()
