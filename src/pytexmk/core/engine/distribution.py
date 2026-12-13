"""TeX 发行版探测与发行版专用参数画像。

职责边界（core 层，纯标准库）：
  * 判定当前编译使用的是 MiKTeX 还是 Web2C / TeX Live 体系；
  * 把两套互不兼容的命令行参数集中成一张画像表，命令构造层只查表、不再写
    发行版分支。

探测只做静态判定（环境变量 + 可执行路径 + PATH 标记），不启动引擎子进程。
两套参数体系互不兼容：误传未知选项会让引擎直接报错退出，因此判定必须唯一、
且以“当前引擎实际来自哪个目录”为准，而不是只看 PATH 里有没有另一套的标记程序。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from enum import Enum


class Distribution(Enum):
    """TeX 发行版体系。

    ``TEXLIVE`` 同时覆盖 Web2C / MacTeX / W32TeX 等共用 kpathsea 与
    ``-cnf-line`` 的体系。
    """

    MIKTEX = "miktex"
    TEXLIVE = "texlive"


#: MiKTeX 标记程序：PATH 中命中任一即视为存在 MiKTeX 安装（兜底判定，
#: 优先级低于“当前引擎路径落在 MiKTeX 目录”）。
_MIKTEX_MARKERS = (
    "initexmf",
    "miktex-pdflatex",
    "miktex-xetex",
    "miktex-lualatex",
)


def _home_env() -> str | None:
    """``MIKTEX_HOME`` 环境变量（既有契约：显式指定 MiKTeX 根目录）。"""
    return os.environ.get("MIKTEX_HOME") or None


def _looks_like_miktex_path(path: str) -> bool:
    """可执行路径是否落在 MiKTeX 目录下（大小写不敏感，兼容 Windows 路径）。"""
    lowered = path.lower().replace("\\", "/")
    if "miktex" in lowered:
        return True
    home = _home_env()
    if home:
        home_l = home.lower().replace("\\", "/").rstrip("/")
        if lowered == home_l or lowered.startswith(home_l + "/"):
            return True
    return False


def _detect_by_markers() -> Distribution:
    if any(shutil.which(name) for name in _MIKTEX_MARKERS):
        return Distribution.MIKTEX
    return Distribution.TEXLIVE


def detect_distribution(program: str | None = None) -> Distribution:
    """判定本次编译使用的 TeX 发行版。

    判定顺序（可靠性从高到低）：

      1. ``MIKTEX_HOME`` 环境变量非空（既有契约）；
      2. ``program``（引擎可执行名，如 ``xelatex``）解析到的实际路径落在
         MiKTeX 目录下；
      3. MiKTeX 标记二进制在 PATH 中命中（兜底，混合安装时可能误判，故排在最后）；
      4. 其余按 Web2C / TeX Live 体系处理。

    ``program`` 缺省或不在 PATH 时退回第 3、4 步；判定结果不缓存，避免环境
    变量或 PATH 在进程内变化后读到过期结论。
    """
    if _home_env():
        return Distribution.MIKTEX

    if program:
        resolved = shutil.which(program)
        if resolved:
            return (
                Distribution.MIKTEX
                if _looks_like_miktex_path(resolved)
                else Distribution.TEXLIVE
            )
    return _detect_by_markers()


def is_miktex(program: str | None = None) -> bool:
    """便捷判定：当前发行版是否为 MiKTeX。"""
    return detect_distribution(program) is Distribution.MIKTEX


@dataclass(frozen=True)
class EngineProfile:
    """某发行版专用的引擎命令行参数。

    Attributes:
        shell_escape_off: 显式关闭 write18 的发行版专用参数；
        print_line: 放宽日志行宽、避免深路径在字符中间折断的参数。
    """

    shell_escape_off: str
    print_line: str


#: 发行版 → 参数画像。两套体系互斥，命令构造层只从这里取值。
_PROFILES: dict[Distribution, EngineProfile] = {
    Distribution.MIKTEX: EngineProfile(
        shell_escape_off="--disable-write18",
        # TeX 默认在 79 列折断；取值远大于任何真实路径，完整路径不再折断。
        print_line="-max-print-line=10000",
    ),
    Distribution.TEXLIVE: EngineProfile(
        shell_escape_off="-no-shell-escape",
        # Web2C 不认 -max-print-line，改用 kpathsea 的 -cnf-line 覆盖
        # max_print_line；pdftex/xetex/luatex 均认。
        print_line="-cnf-line=max_print_line=100000",
    ),
}


def profile_for(program: str | None = None) -> EngineProfile:
    """取当前发行版对应的引擎参数画像。"""
    return _PROFILES[detect_distribution(program)]


def shell_escape_off_flag(program: str | None = None) -> str:
    """显式关闭 write18 的发行版专用参数（兼容旧调用名）。

    只省略 ``-shell-escape`` 并不等于关闭：MiKTeX 默认允许 restricted
    ``\\write18``，日志里仍会写 ``restricted \\write18 enabled``。
    """
    return profile_for(program).shell_escape_off
