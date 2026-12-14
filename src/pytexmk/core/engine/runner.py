"""
PyTeXMK

模块职责边界（五层架构 core 层）：【编译执行 facade + 对检测的最小必要组合调用】。
  具体职责：
    1. 组合 LaTeX 命令构造、外部工具执行与编译状态检测。
    2. 原生目录构建（-output-directory）：辅助文件不再往返搬运。
  调用依赖关系拓扑：
    core.engine.run(plan) 实例化 CompileLaTeX 执行实际编译 + 检测编排。
    CompileLaTeX 通过 self.detector 持有 CompilationDetector 引用，检测方法直接走 .detector.*。
  下游依赖：
    io.process / io.file_ops / io.env / base / core.detection
"""

import logging
from pathlib import Path

from pytexmk.base.errors import EXIT_COMPILE_FAILED, PyTeXMKError
from pytexmk.base.i18n import set_language
from pytexmk.base.output import NULL_OUTPUT, OutputPort
from pytexmk.core.detection import CompilationDetector
from pytexmk.core.shared.plan import DEFAULT_INDEX_OPTIONS, IndexOptions
from pytexmk.io.file_ops import FileMoveRemoveManager
from pytexmk.io.process import MySubProcess, SubprocessFailedError

from ..shared.signals import BibEngine
from ..tools.external_tools import ExternalToolRunner
from ..tools.xindy import (
    absolutize_xindy_tokens,
    is_xindy_command,
    xindy_fallback_workdirs,
    xindy_perl_command,
)
from .distribution import is_miktex, shell_escape_off_flag
from .latex_command import (
    DEFAULT_INTERACTION,
    SHELL_ESCAPE_FALSE_VALUES,
    SHELL_ESCAPE_PATTERNS,
    LatexCommandBuilder,
    detect_shell_escape,
    effective_interaction,
    normalize_shell_escape_flag,
)

_ = set_language("diagnostics")

#: 写进 PyTeXLogs captured_outputs 的尾部上限；优先保留错误行，避免大日志撑爆报告。
_MAX_CAPTURED_OUTPUT = 64_000

__all__ = [
    "BibEngine",
    "CompileLaTeX",
    "DEFAULT_INTERACTION",
    "SHELL_ESCAPE_FALSE_VALUES",
    "SHELL_ESCAPE_PATTERNS",
    "absolutize_xindy_tokens",
    "detect_shell_escape",
    "effective_interaction",
    "is_miktex",
    "is_xindy_command",
    "normalize_shell_escape_flag",
    "shell_escape_off_flag",
    "xindy_fallback_workdirs",
    "xindy_perl_command",
]


class CompileLaTeX:
    def __init__(
        self,
        project_name,
        compiled_program,
        out_files,
        aux_files,
        outdir,
        auxdir,
        non_quiet,
        shell_escape=False,
        synctex=True,
        native=False,
        extra_args=None,
        interaction=None,
        jobname=None,
        index_options: IndexOptions = DEFAULT_INDEX_OPTIONS,
        output: OutputPort | None = None,
        failure_reporter=None,
    ):
        self.logger = logging.getLogger(__name__)
        self.output = output or NULL_OUTPUT
        self.failure_reporter = failure_reporter

        self.project_name = project_name
        self.compiled_program = compiled_program
        self.out_files = out_files
        self.aux_files = aux_files
        self.auxdir = auxdir
        self.outdir = outdir
        self.non_quiet = non_quiet
        self.shell_escape = bool(shell_escape)
        self.synctex = bool(synctex)
        self.native = bool(native)
        self.extra_args = list(extra_args or [])
        self.interaction = interaction
        self.jobname = jobname or project_name

        self.MRO = FileMoveRemoveManager()
        self.MSP = MySubProcess(
            outdir,
            auxdir,
            self.jobname,
            stream_output=self.non_quiet,
            output=self.output,
        )

        self.detector = self._make_detector(index_options)
        self.command = self._make_command()
        self.tools = self._make_tools()

    def _make_detector(self, index_options: IndexOptions) -> CompilationDetector:
        return CompilationDetector(
            project_name=self.project_name,
            compiled_program=self.compiled_program,
            out_files=self.out_files,
            aux_files=self.aux_files,
            outdir=self.outdir,
            auxdir=self.auxdir,
            non_quiet=self.non_quiet,
            MRO=self.MRO,
            jobname=self.jobname,
            native=self.native,
            index_options=index_options,
        )

    def _make_command(self) -> LatexCommandBuilder:
        return LatexCommandBuilder(
            project_name=self.project_name,
            compiled_program=self.compiled_program,
            auxdir=self.auxdir,
            native=self.native,
            synctex=self.synctex,
            shell_escape=self.shell_escape,
            jobname=self.jobname,
            interaction=self.interaction,
            extra_args=self.extra_args,
        )

    def _make_tools(self) -> ExternalToolRunner:
        return ExternalToolRunner(
            msp_getter=lambda: self.MSP,
            out_files=self.out_files,
            aux_files=self.aux_files,
            non_quiet=self.non_quiet,
            native=self.native,
            auxdir=self.auxdir,
            outdir=self.outdir,
            jobname=self.jobname,
            output=self.output,
            on_subprocess_failure=self._on_subprocess_failure,
            logger=self.logger,
        )

    def _has_dedicated_log(self, step: str) -> bool:
        """该步骤是否已有可解析的专用日志；有则不重复传 captured_outputs。"""
        aux = Path(self.auxdir)
        suffix = {
            "biber": ".blg",
            "bibtex": ".blg",
            "bib2gls": ".glg",
        }.get(step)
        if suffix is not None:
            return (aux / f"{self.jobname}{suffix}").is_file()
        if step == "pythontex":
            # PythonTeX 没有统一的错误日志；捕获输出是唯一的失败证据。
            return False
        if step == "dvipdfmx":
            return False
        # LaTeX 引擎失败通常仍会留下主 .log（可能是截断的）。
        return (aux / f"{self.jobname}.log").is_file()

    def _on_subprocess_failure(
        self,
        step: str | None = None,
        exc: SubprocessFailedError | None = None,
    ):
        """统一处理 SubprocessFailedError：调用方注入诊断器后退出。

        ``step_status`` 总是传给 PyTeXLogs，让“退出码非零但没有专用日志”的
        外部工具也生成一条可定位错误；``captured_outputs`` 只在没有专用日志
        时传，避免已有 ``.blg/.glg`` 时重复解析同一 step。

        ``failure_reporter`` 只由 CLI 展示层显式传入；core 不默认绑定诊断函数，
        避免直接调用 ``engine.run`` 时出现“分析但不显示”的隐式行为。
        """
        step_status = {step: "failed"} if step else None
        captured_outputs = None
        if step and exc is not None and not self._has_dedicated_log(step):
            output = "\n".join(
                part for part in (exc.stdout or "", exc.stderr or "") if part
            ).strip()
            if output:
                if len(output) > _MAX_CAPTURED_OUTPUT:
                    output = _("…（前文已截断）\n") + output[-_MAX_CAPTURED_OUTPUT:]
                captured_outputs = {step: output}
        if self.failure_reporter is not None:
            self.failure_reporter(
                self.jobname,
                self.auxdir,
                root_file=f"{self.project_name}.tex",
                translate_fn=set_language("diagnostics"),
                step_status=step_status,
                captured_outputs=captured_outputs,
            )
        raise PyTeXMKError(EXIT_COMPILE_FAILED)

    def _latex_command(self) -> list[str]:
        return self.command.build()

    def compile_tex(self):
        command = self._latex_command()
        try:
            self.MSP.run_command(
                command, self.out_files, self.aux_files, self.compiled_program
            )
        except SubprocessFailedError as exc:
            self._on_subprocess_failure(self.compiled_program.lower(), exc)

    def compile_bib(self, bib_engine):
        self.tools.compile_bib(bib_engine)

    def compile_bib2gls(self):
        self.tools.compile_bib2gls()

    def _pythontex_code_path(self) -> Path | None:
        return self.tools.pythontex_code_path()

    def has_pythontex_code(self) -> bool:
        return self.tools.has_pythontex_code()

    def compile_pythontex(self):
        self.tools.compile_pythontex()

    def compile_index(self, cmd):
        self.tools.compile_index(cmd)

    def compile_xdv(self):
        self.tools.compile_xdv()

    def verify_pdf_exists(self) -> bool:
        return self.tools.verify_pdf_exists()
