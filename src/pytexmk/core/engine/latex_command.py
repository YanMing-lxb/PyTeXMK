"""LaTeX 命令行构造：只决定参数，不执行子进程。"""

import os
import re
import shutil
from pathlib import Path

#: 触发 ``-shell-escape`` 的宏包/命令特征。
#: 默认不再无条件开启：只有源码真的用到这些能力时才开，避免给任意 .tex
#: 默认授予执行外部程序的权限（C5）。
SHELL_ESCAPE_PATTERNS = (
    re.compile(r"\\usepackage(?:\[[^\]]*\])?\{minted\}"),
    re.compile(r"\\usepackage(?:\[[^\]]*\])?\{pythontex\}"),
    re.compile(r"\\usepackage(?:\[[^\]]*\])?\{shellesc\}"),
    re.compile(r"\\usepackage(?:\[[^\]]*\])?\{svg\}"),
    re.compile(r"\\usepackage(?:\[[^\]]*\])?\{gnuplottex\}"),
    re.compile(r"\\tikzexternalize"),
    re.compile(r"\\write18"),
    re.compile(r"\\directlua"),
    re.compile(r"\\py\b|\\(pyc|pyb|pys)"),
)

SHELL_ESCAPE_FALSE_VALUES = ("false", "0", "no", "off")

#: 默认的 TeX 交互模式。安静模式**不再**改变 TeX 的运行方式：``-q`` / ``-nq``
#: 只决定"编译过程日志是否打到终端"。
#:
#: 旧实现让安静模式走 ``-interaction=batchmode``，于是同一份文档"加不加 -nq"
#: 走的是两套 TeX 语义（batchmode 会吞掉终端提示、遇错也不停），出问题时无法
#: 判断是 PyTeXMK 卡住还是 TeX 本身行为不同。要 batchmode 请写进配置
#: ``[build] interaction``（命令行不再提供该开关）。
DEFAULT_INTERACTION = "nonstopmode"


def effective_interaction(explicit: str | None = None) -> str:
    """本次编译实际使用的 ``-interaction`` 模式（显式设置优先，其余取默认）。"""
    return explicit or DEFAULT_INTERACTION


def normalize_shell_escape_flag(value: object) -> bool:
    """把 ``true/false/1/0/yes/no/on/off`` 字符串统一成 bool。

    ``state.shell_escape`` 是字符串（值域含 ``auto``），直接 ``bool("false")``
    会得到 True —— 这正是历史上 ``--no-shell-escape`` 与
    ``[build] shell_escape = false`` 双双失效的原因（-shell-escape 照旧加上）。
    """
    return str(value).strip().lower() not in SHELL_ESCAPE_FALSE_VALUES


def detect_shell_escape(tex_files) -> bool:
    """扫描源码判断是否需要 ``-shell-escape``。"""
    for path in tex_files:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if any(pattern.search(text) for pattern in SHELL_ESCAPE_PATTERNS):
            return True
    return False


#: MiKTeX 特有的可执行文件特征；命中任一即判定为 MiKTeX。
_MIKTEX_MARKERS = ("initexmf", "miktex-pdflatex", "miktex-xetex", "miktex-lualatex")

#: MiKTeX 的日志行宽上限。TeX 默认在 79 列折断，深路径会断在字符中间，解析侧
#: 无法可靠还原；这里直接从源头放宽（取值远大于任何真实路径）。
_MAX_PRINT_LINE = 10000


def is_miktex() -> bool:
    """当前 TeX 发行版是否为 MiKTeX。

    MiKTeX 与 TeX Live 在若干参数上互不兼容（``--disable-write18`` vs
    ``-no-shell-escape``、``-max-print-line`` 仅 MiKTeX 提供），因此按发行版
    特征选择参数，而不是两条都传 —— 未知选项会让引擎直接报错退出。
    """
    if os.environ.get("MIKTEX_HOME"):
        return True
    return any(shutil.which(name) for name in _MIKTEX_MARKERS)


def shell_escape_off_flag() -> str:
    """``--no-shell-escape`` 对应的**发行版专用**关闭参数。

    只省略 ``-shell-escape`` 并不等于关闭：MiKTeX 默认允许
    ``restricted \\write18``，日志里仍会写 ``restricted \\write18 enabled``。
    MiKTeX 必须显式 ``--disable-write18``；TeX Live / MacTeX 用
    ``-no-shell-escape``。按发行版特征选择，而不是两条都传（未知选项会让
    引擎直接报错退出）。
    """
    if is_miktex():
        return "--disable-write18"
    return "-no-shell-escape"


class LatexCommandBuilder:
    """按构建计划拼出 LaTeX 命令行；不读取文件、不执行进程。"""

    def __init__(
        self,
        *,
        project_name: str,
        compiled_program: str,
        auxdir: str | Path,
        native: bool,
        synctex: bool,
        shell_escape: bool,
        jobname: str,
        interaction: str | None,
        extra_args: list[str],
    ):
        self.project_name = project_name
        self.compiled_program = compiled_program
        self.auxdir = auxdir
        self.native = native
        self.synctex = synctex
        self.shell_escape = shell_escape
        self.jobname = jobname
        self.interaction = interaction
        self.extra_args = extra_args

    def interaction_flag(self) -> str:
        # 安静与非安静都用同一个 nonstopmode：两者的 TeX 行为必须完全一致，
        # 差别只应出现在"输出是否显示"上（见 DEFAULT_INTERACTION 的说明）。
        return f"-interaction={effective_interaction(self.interaction)}"

    def build(self) -> list[str]:
        command = [
            self.compiled_program.lower(),
            "-recorder",  # 产出 .fls：依赖收集（投稿打包/PDF 修复范围）都靠它
            "-file-line-error",
            "-halt-on-error",
        ]
        if is_miktex():
            # TeX 默认在 79 列折断输出，长路径会断在字符中间，日志解析拿到的是
            # 半截路径（编辑器跳转/SARIF 定位随之失效）。MiKTeX 支持放宽行宽，
            # 从这里根治；TeX Live 无此参数，只能靠解析侧拼接兜底。
            command.append(f"-max-print-line={_MAX_PRINT_LINE}")
        if self.synctex:
            # 编辑器正/反向跳转依赖它；投稿版可在配置里设 synctex = false 关掉
            command.append("-synctex=1")
        command.append(self.interaction_flag())
        if self.shell_escape:
            command.insert(1, "-shell-escape")
        else:
            # 显式关闭必须落到发行版真正认的禁用参数，否则 MiKTeX 仍是
            # `restricted \write18 enabled`，配置里的 shell_escape = false 形同虚设。
            command.insert(1, shell_escape_off_flag())
        if self.native:
            command.append(f"-output-directory={Path(self.auxdir).resolve()}")
        if self.jobname and self.jobname != self.project_name:
            command.append(f"-jobname={self.jobname}")
        elif self.native:
            command.append(f"-jobname={self.project_name}")
        if not self.native and self.compiled_program == "XeLaTeX":
            # 传统两段式：先出 .xdv 再 dvipdfmx。原生构建直接出 PDF，省掉这一步
            command.append("-no-pdf")
        command.extend(self.extra_args)
        command.append(f"{self.project_name}.tex")
        return command
