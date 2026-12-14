import logging
import shutil
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Self

from pytexmk.base.i18n import set_language
from pytexmk.base.output import NULL_OUTPUT, OutputPort

from .command import print_command
from .env import child_env, ensure_writable_temp, external_process_scope
from .file_ops import FileMoveRemoveManager
from .process_stream import SubprocessStreamMixin

_ = set_language("subprocess_runner")



def _announce_running(
    program_name: str, output: OutputPort | None = None
) -> None:
    """"正在跑"提示：一行静态文字，**不建** rich 的 Live/status。

    旧实现用 ``console.status()`` 打转圈：Live 有一条每 100ms 写一次终端的刷新
    线程，而它写终端时是持着 Live 的锁的。只要那次写被阻塞（Windows 控制台被
    鼠标选中进入标记模式、终端渲染被挂起、输出流卡住），主线程退出 spinner 时
    就会永远等锁 —— 现象正是"卡在正在编译、一个字节也不再输出"，且只有安静
    模式会踩到（非安静模式压根不建 Live）。这里改成普通的一行 print。
    """
    (output or NULL_OUTPUT).line(
        _("正在%(prog)s…") % {"prog": program_name}, "accent"
    )



class SubprocessFailedError(Exception):
    def __init__(
        self, command, exit_code, stdout, stderr, output_truncated: bool = False
    ):
        self.command = command
        self.exit_code = exit_code
        self.stdout = stdout
        self.stderr = stderr
        #: 是否因为孙进程握着管道而提前停止读取（此时 stdout/stderr 可能不完整）。
        self.output_truncated = output_truncated
        super().__init__(f"Command {command} failed with exit code {exit_code}")

    @classmethod
    def launch_failed(cls, command: list, stdout: str, error: OSError) -> Self:
        """子进程无法启动（命令不存在、权限不足等）。"""
        return cls(command=command, exit_code=-1, stdout=stdout, stderr=str(error))


class SubprocessExecutionMixin:
    def run_command(
        self,
        command: list,
        out_files: list[str],
        aux_files: list[str],
        program_name: str | None = None,
        stdout_path: str | None = None,
        cwd: Path | None = None,
        log_hint: bool = True,
        extra_env: dict[str, str] | None = None,
    ) -> bool:
        """执行外部命令。

        ``log_hint``：失败时是否提示"查看 LaTeX .log"。索引工具（makeindex /
        xindy / makeglossaries）的错误只出现在它们自己的输出里，不会进 .log，
        对它们提示 .log 会把真正原因藏起来，调用方应传 False。
        """
        start_time = time.time()
        run_cwd = cwd or Path.cwd()
        program_name = program_name or _("执行命令")
        self.last_output_truncated = False
        # 外部程序（TeX 引擎等）必须拿到净化后的环境，否则打包目录里的同名库
        # 会被优先加载（见 pytexmk.runtime_env 的说明）。
        env = child_env()
        if extra_env:
            env.update(extra_env)
        # 部分受限环境里 Python 与它启动的 TeX 工具都写不了 %TEMP%：xelatex 会在
        # shipout 阶段被杀掉（日志截断在 `[1`、留下 main.synctex(busy)），xindy 也会
        # 因为建不出临时文件报 Win32 267。这里探测一次，不可写就改用项目内目录。
        env, _temp_override = ensure_writable_temp(env, run_cwd / ".pytexmk-tmp")
        temp_fallback = Path(_temp_override) if _temp_override else None
        if _temp_override:
            self.logger.warning(
                _("系统临时目录不可写，本次编译改用 %(dir)s")
                % {"dir": _temp_override}
            )
        try:
            print_command(command, run_cwd, output=self.output)
            if stdout_path is not None:
                process, stdout_text, stderr_text = self._execute_redirected(
                    command, run_cwd, env, stdout_path, program_name
                )
            else:
                process, stdout_text, stderr_text = self._execute_streaming(
                    command, run_cwd, env, program_name
                )

            exit_code = process.returncode
            if exit_code == 0:
                self.output.line(
                    _("[√] 运行 %(prog)s 成功 (耗时: %(dur)s)")
                    % {
                        "prog": program_name,
                        "dur": self._format_duration(time.time() - start_time),
                    },
                    "success",
                )
                return True

            self._raise_failure(
                command=command,
                program_name=program_name,
                out_files=out_files,
                aux_files=aux_files,
                log_hint=log_hint,
                stdout_text=stdout_text,
                stderr_text=stderr_text,
                # 子进程在兜底等待内仍未退出时 returncode 是 None：按 -1 报失败，
                # 不要把 "None" 拼进提示里。
                returncode=-1 if exit_code is None else exit_code,
            )
        except SubprocessFailedError:
            raise
        except OSError as e:
            self.logger.error(
                _("%(prog)s 无法启动: %(err)s") % {"prog": program_name, "err": str(e)}
            )
            raise SubprocessFailedError.launch_failed(command, "", e) from e
        finally:
            # 兜底目录是本工具创建的临时工作区；每次外部命令结束后清掉，
            # 避免受限环境里越积越多。用户系统自己的 TEMP 不归我们清理。
            if temp_fallback is not None:
                shutil.rmtree(temp_fallback, ignore_errors=True)

    def _execute_redirected(
        self,
        command: list,
        run_cwd: Path,
        env: dict,
        stdout_path: str,
        program_name: str,
    ) -> tuple[subprocess.Popen, str, str]:
        """stdout 重定向到文件、stderr 走管道的执行分支。"""
        # 输出重定向到文件（调用方要求把工具 stdout 落盘时）。
        # 关键：stderr **不能**并入这个文件。stdout 往往是工具产出的正式内容
        # （源码/清单），而 MiKTeX 的 log4cxx 告警（数据目录不可写时必有）走
        # stderr；一旦合并，产物第一行就是 "log4cxx: ..."，后续编译/解析立即报错。
        # 这里改成单独收 stderr 到管道，既不污染产物，又能在失败时把真正原因
        # 带进异常。
        output_dir = Path(stdout_path).parent
        if not output_dir.exists():
            output_dir.mkdir(parents=True, exist_ok=True)
        target = Path(stdout_path)
        # 先写同目录临时文件，成功后再原子替换目标：旧实现直接以 "w" 打开目标，
        # 若目标恰好是某个输入文件（输出==输入）或进程中途失败，原文件已经被
        # 截断成 0 字节，无法恢复。
        tmp_path = target.with_name(f".{target.name}.{time.time_ns()}.tmp")
        stdout_text = ""
        stderr_text = ""
        try:
            with tmp_path.open("w", encoding="utf-8") as stdout_file:
                with external_process_scope():
                    process = subprocess.Popen(
                        command,
                        stdout=stdout_file,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        cwd=run_cwd,
                        env=env,
                    )
                try:
                    _announce_running(program_name, self.output)
                    # stdout 已重定向到文件，stderr 用与流式路径同一套有界收尾：
                    # 子进程退出后，孙进程即使继续握着 stderr 也不能无限等。
                    stderr_text, _truncated = self._drain_stream(
                        process,
                        process.stderr,
                        program_name,
                        display=False,
                        heartbeat=True,
                    )
                    # 管道由 PipePump 的读线程关闭；这里不能直接 close
                    # 仍在 read 的流（Windows 会同步等待后台进程释放句柄）。
                except KeyboardInterrupt:
                    self._interrupt_process(process, program_name)
                    raise
            # 重定向模式：从文件读回 stdout 文本
            try:
                stdout_text = tmp_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                stdout_text = ""
            if process.returncode == 0:
                try:
                    self._publish_redirected(tmp_path, target)
                except OSError as exc:
                    message = _("无法发布重定向输出: ") + f"{target}: {exc}"
                    self.logger.error(message)
                    raise SubprocessFailedError(
                        command, -1, stdout_text, message
                    ) from exc
            if stderr_text.strip():
                # 只进 debug 通道：正常流程不必把工具噪声打到终端，
                # 但 -vb 之外的排查（日志文件）仍能看到完整原因。
                self.logger.debug("%s stderr:\n%s", program_name, stderr_text.strip())
            return process, stdout_text, stderr_text
        finally:
            # 成功发布后 tmp 已被 replace；失败、Ctrl+C、任意异常时
            # 这里兜底清掉半成品，输出目录不会留下 .<name>.<ns>.tmp。
            with suppress(OSError):
                tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _publish_redirected(source: Path, target: Path) -> None:
        """发布完整文件，Windows 后台进程仍持有 stdout 时用独立副本。"""
        try:
            source.replace(target)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) != 32:
                raise

        # Windows 上后台进程可能仍持有源文件句柄。先复制到另一个同目录
        # 临时文件，最终仍以原子替换发布，避免覆盖写截断上一次的结果。
        staged = source.with_suffix(".publish.tmp")
        try:
            shutil.copyfile(source, staged)
            staged.replace(target)
        finally:
            with suppress(OSError):
                staged.unlink(missing_ok=True)

    def _execute_streaming(
        self, command: list, run_cwd: Path, env: dict, program_name: str
    ) -> tuple[subprocess.Popen, str, str]:
        """stdout 合并 stderr：非安静模式逐行显示，安静模式只留一行静态提示。"""
        with external_process_scope():
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
                cwd=run_cwd,
                env=env,
            )
        if not self.stream_output:
            _announce_running(program_name, self.output)
        stdout_text, _truncated = self._drain_stream(
            process,
            process.stdout,
            program_name,
            display=self.stream_output,
        )
        # 关闭动作由 PipePump 的读线程完成；主线程直接 close 仍在
        # read 的同一管道会阻塞到后台孙进程退出（Windows 句柄语义）。
        return process, stdout_text, ""



class SubprocessFailureMixin:
    def _format_duration(self, seconds: float) -> str:
        if seconds > 60:
            return f"{seconds // 60:.0f}m {seconds % 60:.2f}s"
        return f"{seconds:.4f}s"

    @staticmethod
    def _terminate_process(proc: subprocess.Popen) -> None:
        """安全终止子进程及其后代，跨平台兼容。

        Windows: LaTeX 工具链（latexmk/biber/makeindex）常产生子进程，
        单纯 proc.terminate() 只杀父进程，会留下孤儿进程。
        这里优先用 taskkill /T /F 杀掉整个进程树。
        POSIX: 先 SIGTERM，再 SIGKILL 兜底。
        """
        if proc.poll() is not None:
            return  # 已退出，无需处理

        try:
            if sys.platform == "win32":
                # taskkill 杀掉进程树，/F 强制
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
            else:
                # POSIX: 先温和终止，500ms 后仍存活则强杀
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
        except subprocess.TimeoutExpired, OSError:
            # 终止过程本身出错（进程已死、权限不足等），忽略
            with suppress(OSError):
                proc.kill()

    def _raise_failure(
        self,
        *,
        command: list,
        program_name: str,
        out_files: list[str],
        aux_files: list[str],
        log_hint: bool,
        stdout_text: str,
        stderr_text: str,
        returncode: int,
    ) -> None:
        """失败分支：搬回产物、拼日志提示并抛 SubprocessFailedError。"""
        self.MRO.move_specific_files(aux_files, ".", self.auxdir)
        self.MRO.move_specific_files(out_files, ".", self.outdir)

        if log_hint:
            log_path = Path(self.auxdir) / f"{self.project_name}.log"
            log_prompt = str(log_path)
            try:
                if log_path.exists():
                    # 3.15：Path.read_bytes() + bytes.count()，一次读入代替逐行 next()，
                    # 大日志（编译失败时常见几十万行）下速度更快，也无须手动管理文件句柄。
                    line_count = log_path.read_bytes().count(b"\n") + 1
                    log_prompt = f"{log_prompt}:{line_count}"
            except OSError:
                pass
        else:
            log_prompt = str(Path(self.auxdir))

        if log_hint:
            self.logger.error(
                _("%(prog)s 编译失败, 请查看日志文件以获取详细信息: %(log)s")
                % {"prog": program_name, "log": log_prompt}
            )
        else:
            # 索引类工具没有 LaTeX 日志可看，只留程序名与退出码
            self.logger.error(
                _("%(prog)s 执行失败 (退出码 %(code)s)")
                % {"prog": program_name, "code": returncode}
            )
        raise SubprocessFailedError(
            command=command,
            exit_code=returncode,
            stdout=stdout_text,
            stderr=stderr_text,
            output_truncated=self.last_output_truncated,
        )


class MySubProcess(
    SubprocessExecutionMixin,
    SubprocessStreamMixin,
    SubprocessFailureMixin,
):
    """子进程 facade：启动、流泵与失败回收拆到 mixin，公开 API 不变。"""

    def __init__(
        self,
        outdir,
        auxdir,
        project_name: str | None = None,
        stream_output: bool = True,
        output: OutputPort | None = None,
    ):
        self.logger = logging.getLogger(__name__)
        self.output = output or NULL_OUTPUT
        self.project_name = project_name
        # ``-nq`` 的唯一职责：把子进程（TeX/biber/makeindex…）的输出实时打到终端。
        # 安静模式只留一行“运行命令”与成功/失败结论，输出仍会被读完并留存，
        # 失败诊断照样能拿到全文（不能因为不显示就停止读取，否则管道会阻塞）。
        self.stream_output = stream_output
        self.outdir = outdir
        self.auxdir = auxdir
        self.MRO = FileMoveRemoveManager()
        #: 上一次外部命令是否因为"进程已退出、管道仍被握着"而提前停止读取。
        #: 成功/失败两条路径都可读；失败时会带进 SubprocessFailedError。
        self.last_output_truncated = False

