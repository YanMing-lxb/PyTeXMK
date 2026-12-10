"""
PyTeXMK

模块职责边界（五层架构 core 层）：一次编译的**输入描述**与**落点派生**。

  ``IndexOptions`` —— 索引系统的两个可配置项。
      过去是 ``detection._INDEX_OPTIONS`` 模块级字典 + ``configure_index()``
      写全局；同一进程里换项目（``-ap`` 批次、投稿包复编）只能靠"导入时就
      设好"来保证正确。现在作为 ``BuildPlan.index`` 随计划走，检测器只读
      自己那份，不再有跨调用串味的路径。

  ``BuildPlan`` —— 替代 ``RUN`` 的 9 个位置参数 + 9 个关键字参数。
      只描述"编译什么、编到哪、用什么开关"，不含任何业务判定；
      收敛判定留在 ``engine``，复用/归档判定留在后续的 ``delivery``。

  ``BuildPaths`` —— ``derive()`` 的纯函数结果：本次构建的落点与文件清单。
      只做字符串派生，不碰磁盘，也不决定"文件是否存在"。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


#: 索引系统的可配置项（原 ``detection._INDEX_OPTIONS`` 的两个键）。
#: ``nomencl_ist`` 由 ``[index] index_style_file`` 覆盖，
#: ``glossaries_tool`` 只允许 makeindex / makeglossaries（schema 已校验）。
@dataclass(frozen=True, slots=True)
class IndexOptions:
    nomencl_ist: str = "nomencl.ist"
    glossaries_tool: str = "makeindex"


#: 默认值单例：供函数签名作默认参数（不可变，多处共享无副作用）。
DEFAULT_INDEX_OPTIONS = IndexOptions()


@dataclass(frozen=True, slots=True)
class BuildPaths:
    """一次构建的落点与文件清单（纯派生，不访问文件系统）。"""

    jobname: str
    outdir: str | Path
    auxdir: str | Path
    out_files: tuple[str, ...]
    aux_files: tuple[str, ...]
    fls_name: str
    pdf_name: str


@dataclass(frozen=True, slots=True)
class BuildPlan:
    """一次主编译的全部输入。

    必填项是"没有合理默认值"的五个落点与两个模式开关；其余保留 ``RUN``
    原有的默认值，逐字未改（``shell_escape="true"``、``synctex=True`` …）。
    """

    project_name: str
    engine: str
    out_files: tuple[str, ...]
    aux_files: tuple[str, ...]
    outdir: str | Path
    auxdir: str | Path
    non_quiet: bool
    draft: bool
    force_rebuild: bool = False      # -f：只影响"能否复用"，不改变编译命令
    shell_escape: str | bool = "true"
    synctex: bool = True
    native: bool = False
    extra_args: tuple[str, ...] = ()
    interaction: str | None = None
    jobname: str | None = None
    max_extra: int | None = None
    quiet: bool = False
    index: IndexOptions = DEFAULT_INDEX_OPTIONS

    def derive(self) -> BuildPaths:
        """按 jobname 解析结果派生产物落点（与 ``CompileLaTeX`` 同口径）。

        ``jobname`` 缺省时与项目主文件名相同：``--jobname`` 只改辅助文件与
        产物名，不改源文件枚举。
        """
        jobname = self.jobname or self.project_name
        return BuildPaths(
            jobname=jobname,
            outdir=self.outdir,
            auxdir=self.auxdir,
            out_files=self.out_files,
            aux_files=self.aux_files,
            fls_name=f"{jobname}.fls",
            pdf_name=f"{jobname}.pdf",
        )
