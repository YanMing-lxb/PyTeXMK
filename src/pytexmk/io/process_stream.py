"""子进程输出泵与有界收尾。"""

import queue
import subprocess
import threading
import time

from pytexmk.base.i18n import set_language

_ = set_language("subprocess_runner")

#: 读取线程的轮询粒度：主线程靠它定期检查"子进程是否已退出 / 是否长时间没输出"。
_READER_POLL_SECONDS = 0.25
#: 输出队列上限。宽限期到点后主线程不再出队，读线程不能把孙进程的后续输出
#: 无限堆进内存；队列满时读线程自然阻塞，形成管道背压。
_OUTPUT_QUEUE_MAX = 1024
#: 连续多少秒没有任何输出，才提示一次"仍在运行"（安静模式下这是唯一的心跳）。
_STALL_NOTICE_SECONDS = 20.0
#: 子进程已退出、但输出管道仍未关闭（它派生的进程还握着写端）时，最多再等多久。
#: 两条执行路径（流式合并 / stdout 重定向）共用这个期限；计时从**检测到进程退出**
#: 开始，而不是从"第一次读空"开始，否则孙进程持续输出会把期限无限推迟。
_EOF_GRACE_SECONDS = 2.0
#: 一次 rich 渲染最多合并多少行输出。逐行 ``console.print`` 在 3000 行的日志上
#: 要 0.3–1.0 s；合并成一段 Text 既保持行序与内容，又省掉每次的布局开销。
_DISPLAY_BATCH_MAX = 200


def _pump_stream(stream, lines: queue.Queue[str | None]) -> None:
    """在独立线程里把 ``stream`` 逐行读进队列，读完后放一个 EOF 哨兵。

    流式路径传 ``process.stdout``，重定向路径传 ``process.stderr``；两者都可能被
    子进程派生的孙进程继承，因此读线程与主循环必须解耦，主循环才能按"进程是否已
    退出"独立做有界收尾。
    """
    try:
        for line in stream:
            lines.put(line)
    except OSError, ValueError:
        # 进程被终止 / 管道被关：当作 EOF，不把异常抛到线程外面去
        pass
    finally:
        lines.put(None)


class SubprocessStreamMixin:
    @staticmethod
    def _start_stream_reader(stream) -> queue.Queue[str | None]:
        """启动输出泵线程，返回读线程与主线程共享的队列。"""
        lines: queue.Queue[str | None] = queue.Queue(maxsize=_OUTPUT_QUEUE_MAX)
        threading.Thread(
            target=_pump_stream,
            args=(stream, lines),
            name="pytexmk-output",
            daemon=True,
        ).start()
        return lines

    def _drain_stream(
        self,
        process: subprocess.Popen,
        stream,
        program_name: str,
        *,
        display: bool,
        heartbeat: bool = True,
    ) -> tuple[str, bool]:
        """把子进程输出读干净，但**不允许**无限期地等下去。

        旧写法只在"这一轮队列为空"时才检查 ``process.poll()``：只要子进程派生的
        孙进程持续写 stdout，主线程就一直命中"有新行"分支，永远看不到父进程已经
        退出；``_EOF_GRACE_SECONDS`` 的钟也就永远不启动。现在把两件事解耦：

          * 每一轮（无论有没有新行）都先检查进程是否退出，退出即开始计宽限期；
          * 宽限期到点就停止读取，即使队列里还有孙进程写来的行；
          * 只有**进程仍在运行**且长时间没输出时才打心跳，已退出的进程不再伪造
            "仍在运行"的提示；
          * 流式（stdout 合并 stderr）与重定向（只读 stderr）共用这套收尾逻辑。

        返回 ``(已收集文本, 是否因宽限期截断)``；截断状态同时写入
        ``self.last_output_truncated``，失败时会带进 ``SubprocessFailedError``。
        """
        lines = self._start_stream_reader(stream)

        collected: list[str] = []
        last_output = time.monotonic()
        exited_at: float | None = None
        next_notice = _STALL_NOTICE_SECONDS
        eof = False
        truncated = False
        empty = object()
        try:
            while True:
                try:
                    item = lines.get(timeout=_READER_POLL_SECONDS)
                except queue.Empty:
                    item = empty

                # 关键次序：先看进程是否已退出，再决定要不要消费新行。
                # 孙进程持续输出时，旧实现会把这里拖到管道真正 EOF。
                now = time.monotonic()
                if exited_at is None and process.poll() is not None:
                    exited_at = now
                # EOF 是真正的终点：即使恰好跨过宽限点，也不应该误报截断。
                if item is None:  # 读线程读到 EOF
                    eof = True
                    break
                if (
                    exited_at is not None
                    and now - exited_at >= _EOF_GRACE_SECONDS
                ):
                    truncated = True
                    break
                if item is not empty:
                    # 顺手把队列里已经排好的行一起取走：一次 rich 渲染代替 N 次。
                    # 安静模式不收显示，但同样批量取，避免逐行 ``get`` 的空转。
                    last_output = now
                    if self._consume_batch(lines, item, empty, collected, display):
                        eof = True
                        break
                    continue

                # 本轮没有任何新输出
                if exited_at is not None:
                    continue
                idle = now - last_output
                next_notice = self._notify_stall(
                    program_name, idle, next_notice, heartbeat
                )
        except KeyboardInterrupt:
            self._interrupt_process(process, program_name)
            self._drain_after_interrupt(lines, collected)
            raise

        self._finish_drain(process, program_name, eof)
        return "".join(collected), truncated

    def _consume_batch(
        self,
        lines: queue.Queue[str | None],
        first: str,
        empty: object,
        collected: list[str],
        display: bool,
    ) -> bool:
        """收集并显示一批输出；返回批中是否已经读到 EOF。"""
        batch, eof = self._drain_batch(lines, first, empty)
        collected.extend(batch)
        self._emit_batch(batch, display)
        return eof

    def _finish_drain(
        self, process: subprocess.Popen, program_name: str, eof: bool
    ) -> None:
        """收尾：未到 EOF 时告警，并补一次有界 wait 取得 returncode。"""
        if not eof:
            self.last_output_truncated = True
            self.logger.debug("%s: 子进程已退出但输出管道未关闭，停止等待", program_name)
            self.output.line(
                _(
                    "%(prog)s 已结束，但输出管道仍未关闭（可能派生了后台进程），"
                    "已停止等待；后续输出可能未收集"
                )
                % {"prog": program_name},
                "warning",
            )
        # EOF 之后子进程通常已经退出；这里补一次有界 wait，确保 returncode 有值，
        # 但绝不无条件阻塞（管道被第三方持有时不代表进程还在跑）。
        try:
            process.wait(timeout=_EOF_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            pass

    def _emit_batch(self, batch: list[str], display: bool) -> None:
        """一次渲染一批输出行；安静模式只收集不显示。"""
        if not display:
            return
        self.output.line(
            "\n".join(line.rstrip("\r\n") for line in batch),
            "muted",
        )

    def _notify_stall(
        self,
        program_name: str,
        idle: float,
        next_notice: float,
        heartbeat: bool,
    ) -> float:
        """长时间无输出时提示一次，返回下一次提示阈值。"""
        if heartbeat and idle >= next_notice:
            self.output.line(
                _("已 %(sec)d 秒没有输出，%(prog)s 仍在运行（加 -nq 可看实时日志）")
                % {"sec": int(idle), "prog": program_name},
                "warning",
            )
            return idle + _STALL_NOTICE_SECONDS
        return next_notice

    def _drain_batch(
        self,
        lines: queue.Queue[str | None],
        first: str,
        empty: object,
    ) -> tuple[list[str], bool]:
        """取走队列里已排好的行；返回 ``(批, 批中是否出现 EOF)``。"""
        batch = [first]
        eof = False
        while len(batch) < _DISPLAY_BATCH_MAX:
            try:
                nxt = lines.get_nowait()
            except queue.Empty:
                break
            if nxt is None:
                eof = True
                break
            if nxt is not empty:
                batch.append(nxt)
        return batch, eof

    def _drain_after_interrupt(
        self, lines: queue.Queue[str | None], collected: list[str]
    ) -> None:
        """Ctrl+C 收尾：把已经缓冲的输出取完，最多等 ``_EOF_GRACE_SECONDS``。"""
        deadline = time.monotonic() + _EOF_GRACE_SECONDS
        while time.monotonic() < deadline:
            try:
                item = lines.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                return
            collected.append(item)

    def _interrupt_process(self, process: subprocess.Popen, program_name: str) -> None:
        """Ctrl+C 的统一处理：换行、提示并终止进程树。"""
        self.output.line("")
        self.output.line(
            _("收到中断信号，正在终止 %(prog)s...") % {"prog": program_name},
            "warning",
        )
        self._terminate_process(process)

