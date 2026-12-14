"""外部编译工具执行：BibTeX/Biber、索引、PythonTeX 与 XDV 转换。"""

import logging
import shlex
from collections.abc import Callable
from pathlib import Path

from pytexmk.base.errors import EXIT_COMPILE_FAILED, PyTeXMKError
from pytexmk.base.i18n import set_language
from pytexmk.base.output import OutputPort
from pytexmk.io.env import is_dir_writable
from pytexmk.io.process import MySubProcess, SubprocessFailedError

from ..shared.signals import BibEngine
from .xindy import (
    XINDY_LAUNCHER_LOG_MARKERS,
    absolutize_xindy_tokens,
    is_xindy_command,
    xindy_fallback_workdirs,
    xindy_perl_command,
)

_ = set_language("compile")


def strip_wrapping_quotes(token: str) -> str:
    """去掉 ``posix=False`` 分词后保留在两端的引号（列表传参时不应带引号）。"""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    return token


class ExternalToolRunner:
    """执行 LaTeX 之外的辅助工具；LaTeX 命令本身由 ``CompileLaTeX`` 发起。"""

    def __init__(
        self,
        *,
        msp_getter: Callable[[], MySubProcess],
        out_files,
        aux_files,
        non_quiet: bool,
        native: bool,
        auxdir: str | Path,
        outdir: str | Path,
        jobname: str,
        output: OutputPort,
        on_subprocess_failure: Callable[..., None],
        logger: logging.Logger,
    ):
        self._msp = msp_getter
        self.out_files = out_files
        self.aux_files = aux_files
        self.non_quiet = non_quiet
        self.native = native
        self.auxdir = auxdir
        self.outdir = outdir
        self.jobname = jobname
        self.output = output
        self.on_subprocess_failure = on_subprocess_failure
        self.logger = logger

    def _on_index_failure(self, program: str, output: str) -> None:
        """索引工具（makeindex / xindy / makeglossaries）失败时的收尾。

        这类失败不会写进 LaTeX ``.log``：真原因（样式文件找不到、xindy 环境
        损坏、.glo 里有非法条目）只在工具自己的输出里。沿用 LaTeX 日志诊断
        只会打印"日志里没有解析出 error 条目"，把原因彻底藏起来。
        """
        tail = "\n".join(output.strip().splitlines()[-12:]) if output else ""
        self.output.line(
            _("索引工具执行失败: %(p)s") % {"p": program},
            "error",
        )
        if tail:
            self.output.stream_line(tail, "muted")
        raise PyTeXMKError(EXIT_COMPILE_FAILED)

    def compile_bib(self, bib_engine):
        if bib_engine == BibEngine.BIBER:
            command = ["biber"]
            if not self.non_quiet:
                command.append("-quiet")
            if self.native:
                # native 构建把 .bcf 写在 auxdir；biber 的 input 目录必须指向
                # auxdir，否则会在项目根目录找不到 main.bcf 并以退出码 5 失败。
                command.extend(
                    [
                        "--input-directory",
                        str(self.auxdir),
                        "--output-directory",
                        str(self.auxdir),
                    ]
                )
            command.append(self.jobname)
        else:
            command = ["bibtex"]
            if self.native:
                # bibtex 把 .bbl 写在 .aux 所在目录，正好落在 auxdir
                command.append(str(Path(self.auxdir) / self.jobname))
            else:
                command.append(self.jobname)

        # TeX Live 的 openout_any=p（paranoid）只允许 bibtex 写到当前目录及
        # 非隐藏子目录：auxdir 配成 `.aux/` 这类隐藏目录时，.blg/.bbl 会被
        # 拒写并报 "Not writing to ... (openout_any = p)"。构建工具写自己的
        # 辅助产物属于预期行为，这里对 bibtex 放开输出目录限制。
        extra_env = None if bib_engine == BibEngine.BIBER else {"openout_any": "a"}

        try:
            self._msp().run_command(
                command,
                self.out_files,
                self.aux_files,
                bib_engine,
                extra_env=extra_env,
            )
        except SubprocessFailedError as exc:
            step = "biber" if bib_engine == BibEngine.BIBER else "bibtex"
            self.on_subprocess_failure(step, exc)

    def compile_bib2gls(self):
        """glossaries-extra + bib2gls：索引条目由 bib2gls 生成。

        历史上 PyTeXMK 只置了 ``bib2gls_mode`` 标记却从不真正调用，
        导致 glossary 永远停在 "Glossary entries have changed" 状态。
        """
        command = ["bib2gls"]
        if not self.non_quiet:
            command.append("--quiet")
        if self.native:
            command.append(f"--dir={Path(self.auxdir).resolve()}")
        command.append(self.jobname)
        try:
            self._msp().run_command(command, self.out_files, self.aux_files, "bib2gls")
        except SubprocessFailedError as exc:
            self.on_subprocess_failure("bib2gls", exc)

    def pythontex_code_path(self) -> Path | None:
        """返回本轮 LaTeX 生成的 ``.pytxcode``；原生构建优先找 auxdir。"""
        candidates = (
            (Path(self.auxdir) / f"{self.jobname}.pytxcode", Path(f"{self.jobname}.pytxcode"))
            if self.native
            else (Path(f"{self.jobname}.pytxcode"), Path(self.auxdir) / f"{self.jobname}.pytxcode")
        )
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return None

    def has_pythontex_code(self) -> bool:
        """首轮 LaTeX 是否产出了 PythonTeX 待处理代码。"""
        return self.pythontex_code_path() is not None

    def compile_pythontex(self):
        """运行 ``pythontex``，把 .pytxcode 里的代码块转成 LaTeX 可读输出。

        PythonTeX 的工作目录必须与 ``.pytxcode`` 所在目录一致：
        原生构建在 auxdir，传统构建在项目根目录。否则 pythontex 找不到
        输入文件，也不会把生成内容写回 LaTeX 期望的位置。
        """
        code_path = self.pythontex_code_path()
        if code_path is None:
            return
        cwd = code_path.parent.resolve()
        command = ["pythontex", self.jobname]
        try:
            self._msp().run_command(
                command,
                self.out_files,
                self.aux_files,
                "pythontex",
                cwd=cwd,
            )
        except SubprocessFailedError as exc:
            self.on_subprocess_failure("pythontex", exc)

    def compile_index(self, cmd):
        # 用 posix=False 分词：POSIX 规则会把 Windows 路径里的反斜杠当转义符，
        # `-s C:\tex\nomencl.ist` 会被拆成 `C:texnomencl.ist` 从而整条命令失败。
        try:
            tokens = shlex.split(cmd[1], posix=False)
        except ValueError as exc:
            # 引号不配对等语法错误：直接用整串单参数执行，至少不会崩在分词上
            self.logger.warning(_("索引命令分词失败，按单参数执行: %(cmd)s (%(e)s)") % {"cmd": cmd[1], "e": exc})
            tokens = [cmd[1]]
        tokens = [strip_wrapping_quotes(tok) for tok in tokens]
        # 原生构建把 .idx/.nlo/.glo 都写在 auxdir 里，索引命令里的路径都是相对
        # 文件名；直接在 auxdir 里执行，命名索引（author.idx）也不需要再猜前缀。
        # 非原生构建此时辅助文件还在项目根目录（编译后才搬去 auxdir），cwd 不变。
        run_cwd = Path(self.auxdir) if self.native else None
        if run_cwd is not None:
            run_cwd.mkdir(parents=True, exist_ok=True)
        base_dir = (Path(run_cwd) if run_cwd is not None else Path.cwd()).resolve()
        # 主程序名也允许带路径（tools 不在 PATH 时由 detection 给出）
        try:
            self._msp().run_command(
                tokens, self.out_files, self.aux_files, cmd[0],
                cwd=run_cwd, log_hint=False,
            )
        except SubprocessFailedError as exc:
            # makeindex/xindy/bib2gls 的真原因经常只写在 stderr（样式文件找不到、
            # xindy 启动失败等）；只取 stdout 会让失败面板只剩空行。两段之间补
            # 换行，避免 stdout 没有尾换行时与 stderr 粘成一行。
            output = "\n".join(
                part.rstrip("\n") for part in (exc.stdout, exc.stderr) if part
            )
            if self._retry_xindy(tokens, base_dir, output):
                return
            self._on_index_failure(cmd[0], output)

    def _retry_xindy(self, tokens: list[str], base_dir: Path, output: str) -> bool:
        """xindy 启动阶段失败时换形态/换目录重试。

        两类失败各有对策：

        * ``Win32 error 267 (ERROR_DIRECTORY)`` —— ``xindy.pl`` 把启动表达式写到
          当前目录，交给内核载入时某些目录（本机实测项目目录、含空格或深层路径）
          会报这个错。对策：改到临时目录、文件参数全部绝对化。
        * ``log4cxx ... 720005`` —— MiKTeX 启动器写不了自己的 ``xindy.log``，
          xindy 压根没被执行。对策：改用 ``perl xindy.pl`` 直接跑，并同样换到
          可写的临时目录。

        只对这些启动期错误重试：``.xdy`` 写错、``.glo`` 格式错之类重试也不会好，
        只会把真实报错刷掉。
        """
        if not is_xindy_command(tokens):
            return False
        path_failure = "267" in output or "ERROR_DIRECTORY" in output
        launcher_failure = all(marker in output for marker in XINDY_LAUNCHER_LOG_MARKERS)
        if not (path_failure or launcher_failure):
            return False

        variants: list[tuple[list[str], str]] = []
        if launcher_failure:
            perl_command = xindy_perl_command(tokens)
            if perl_command:
                variants.append((perl_command, "perl xindy.pl"))
        if path_failure or not variants:
            variants.append((absolutize_xindy_tokens(tokens, base_dir), "xindy"))

        for command, label in variants:
            for workdir in [base_dir, *xindy_fallback_workdirs()]:
                if label == "xindy" and workdir == base_dir:
                    continue  # 原始形态已经在 base_dir 试过了
                if not is_dir_writable(workdir):
                    continue
                self.logger.warning(
                    _("xindy 启动失败（%(reason)s），改用 %(label)s 在 %(dir)s 重试（文件参数已转为绝对路径）")
                    % {
                        "reason": _("启动器日志不可写") if launcher_failure else "Win32 267",
                        "label": label,
                        "dir": workdir,
                    },
                )
                try:
                    self._msp().run_command(
                        command, self.out_files, self.aux_files, tokens[0],
                        cwd=workdir, log_hint=False,
                    )
                except SubprocessFailedError:
                    continue
                return True
        return False

    def compile_xdv(self):
        if self.native:
            xdv = Path(self.auxdir) / f"{self.jobname}.xdv"
            pdf = Path(self.outdir) / f"{self.jobname}.pdf"
            command = ["dvipdfmx", "-V", "2.0", "-o", str(pdf), str(xdv)]
        else:
            command = ["dvipdfmx", "-V", "2.0", f"{self.jobname}"]
        if not self.non_quiet:
            command.insert(1, "-q")
        try:
            self._msp().run_command(command, self.out_files, self.aux_files, "dvipdfmx")
        except SubprocessFailedError as exc:
            self.on_subprocess_failure("dvipdfmx", exc)

    def verify_pdf_exists(self) -> bool:
        """编译结束后确认 PDF 真的产出。

        候选顺序覆盖三种落点：outdir（本轮已归档/同目录构建）、auxdir
        （native 构建）、项目根目录（``--no-native`` + dvipdfmx）。
        旧实现漏了根目录，非原生构建每次都会误报“未检测到编译输出的 PDF”。
        """
        candidates = (
            Path(self.outdir) / f"{self.jobname}.pdf",
            Path(self.auxdir) / f"{self.jobname}.pdf",
            Path(f"{self.jobname}.pdf"),
        )
        return any(p.exists() and p.stat().st_size > 0 for p in candidates)
