"""PyTeXMK CLI 工作流共享状态：按职责分组的运行时容器。"""

import argparse
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ..core.project import MainFileOperation
from ..core.reporting.diagnostics import LogSummary
from ..core.shared.plan import IndexOptions
from ..io.file_ops import FileMoveRemoveManager
from ..io.layout import AUX_SUFFIXES, OUT_SUFFIXES, SYNCTEX_SUFFIXES
from ..io.pdf import PdfFileOperation

# `-pv` 不带文件名时的哨兵值，须与 cli_args 中 argparse 的 const 保持一致
PREVIEW_AFTER_COMPILE = "preview after compile"

# 输出/辅助文件后缀统一由 pytexmk.layout 维护（含"不要写裸 .gz"等约束说明）
SUFFIXES_OUT = OUT_SUFFIXES
SUFFIXES_AUX = AUX_SUFFIXES

# 支持的魔法注释键（% !TEX <key> = <value>）
MAGIC_COMMENT_KEYS = ["program", "root", "outdir", "auxdir"]


@dataclass(slots=True)
class RunContext:
    """一次 CLI 运行不可变的输入上下文。"""

    args: argparse.Namespace
    logger: logging.Logger
    config_dict: dict = field(default_factory=dict)
    #: 解析出的实际工作目录（子项目目录或项目根）；批次侧定位日志/产物用。
    work_root: Path | None = None
    #: 进入 work_root 之前的原始终端目录；面板相对路径 / 日志链接的基准。
    root_cwd: Path | None = None


@dataclass(slots=True)
class ProjectState:
    """主文件、目录与派生文件清单。"""

    default_file: str = "main"
    #: 主文件是否来自显式选择（命令行文档或文件型子项目别名）。
    #: 为 True 时配置文件里的 default_file 不得覆盖它——否则 `-s one`
    #: （one="one/paper.tex"）会被根配置的 default_file="main" 抢走。
    explicit_default: bool = False
    compiled_program: str = "XeLaTeX"
    non_quiet: bool = False
    outdir: str = "./Build/"
    auxdir: str = "./Auxiliary/"
    project_name: str = ""
    output_name: str = ""             # 输出名，始终由主文件名派生
    out_files: list[str] = field(default_factory=list)
    aux_files: list[str] = field(default_factory=list)
    aux_regex_files: list[str] = field(default_factory=list)
    #: ``[index]`` 段的两个可配置项；随 BuildPlan 进检测器，不再是模块级全局。
    index_options: IndexOptions = field(default_factory=IndexOptions)
    #: 根目录扫描结果。
    main_files_in_root: list[str] = field(default_factory=list)
    all_magic_comments: dict = field(default_factory=dict)
    magic_comments: dict = field(default_factory=dict)

    def refresh_file_lists(self, name: str | None = None) -> None:
        """按 ``name``（缺省 ``output_name``）重算输出/辅助文件清单。

        新增后缀只在 ``layout`` 里加一次，所有调用点都走这里，避免漏改其中一处。
        """
        base = name if name is not None else self.output_name
        self.out_files = [f"{base}{suffix}" for suffix in SUFFIXES_OUT]
        self.aux_files = [f"{base}{suffix}" for suffix in SUFFIXES_AUX]
        # 递归清理（-ca）额外认两种 SyncTeX：只删编译定位产物，不用裸 `.gz`
        # 通配，否则会把用户自己的 .gz 数据文件一并删掉。
        # 后缀内的点必须转义；末尾必须加 `$` 锚点：旧实现只有 ".*\.aux"，
        # 会把 `chapter.aux.notes.tex` 这类**源文件**当成 .aux 产物删除。
        self.aux_regex_files = [
            f".*{re.escape(suffix)}$" for suffix in SUFFIXES_AUX
        ]
        self.aux_regex_files.extend(
            rf".*{re.escape(suffix)}$" for suffix in SYNCTEX_SUFFIXES
        )


@dataclass(slots=True)
class BuildOptions:
    """构建行为（配置文件 / 命令行可覆盖）。"""

    native_build: bool = True
    shell_escape: str = "true"       # true | false | auto（默认开启）
    synctex: bool = True              # 是否生成 .synctex.gz（编辑器跳转依赖）
    interaction: str = ""
    extra_args: list[str] = field(default_factory=list)
    max_extra_compilations: int = 8
    preflight_enabled: bool = True
    preflight_depth: int = 2


@dataclass(slots=True)
class SubmissionOptions:
    """投稿打包（[submission] 段，`-sp` 使用）。"""

    submission_reproducible: bool = True       # 打包时固定时间戳/排序，可复现
    submission_output_dir: str = "./Submission/"  # 投稿包输出目录
    submission_keep_preamble: bool = False     # 保留原导言区（不注释 fontspec 等）
    submission_preset: str = "default"         # default | em（Editorial Manager 平铺包）


@dataclass(slots=True)
class RunStats:
    """累加统计与面板回调。"""

    start_time: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    #: 单调时钟基准：统计表用 perf_counter 差值，避免 NTP/夏令时跳变。
    start_perf: float = field(default_factory=time.perf_counter)
    runtime_dict: dict = field(default_factory=dict)
    preview_after_compile: bool = False
    #: 本轮日志诊断计数（警告/报错/可用性）；批次子项目回传批次侧回填面板。
    last_summary: LogSummary | None = None
    #: 捕获的警告分组展开文本（curated 面板在后处理段日志路径下方渲染）。
    warning_block: str = ""
    #: 每轮 LaTeX 结束后的回调 ``(轮次, 耗时秒)``；仅 curated 面板模式挂接。
    round_callback: Callable[[int, float], None] | None = None


@dataclass(slots=True)
class ToolSet:
    """全流程单例复用的工具实例。"""

    mfo: MainFileOperation = field(default_factory=MainFileOperation)
    mro: FileMoveRemoveManager = field(default_factory=FileMoveRemoveManager)
    pfo: PdfFileOperation = field(default_factory=PdfFileOperation)


@dataclass(slots=True)
class WorkflowState:
    """run_workflow 全流程共享的运行时状态。

    运行时参数按「内置默认值 → 配置文件 → 魔法注释 → 命令行」的优先级，
    依次由 bootstrap.bootstrap / resolve_target / apply_magic_comments 覆盖赋值。

    状态按职责组合为六个对象；slots=True 让字段集在类层面固定，字段名拼错立即
    AttributeError，而不是悄悄新建属性。
    """

    context: RunContext
    project: ProjectState = field(default_factory=ProjectState)
    build: BuildOptions = field(default_factory=BuildOptions)
    submission: SubmissionOptions = field(default_factory=SubmissionOptions)
    stats: RunStats = field(default_factory=RunStats)
    tools: ToolSet = field(default_factory=ToolSet)
