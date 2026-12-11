"""xindy 命令识别与 Windows 启动失败兜底。"""

import contextlib
import os
import shutil
from pathlib import Path

from pytexmk.io.env import is_dir_writable

# xindy 家族的工具名（texindy 只是带默认样式的包装）
_XINDY_TOOLS = frozenset({"xindy", "texindy"})
# 这些选项的值是文件路径，换工作目录重试时必须改成绝对路径
_XINDY_FILE_OPTIONS = frozenset({"-M", "-t", "-o", "-x", "-i", "-s"})

XINDY_LAUNCHER_LOG_MARKERS = ("720005", "log4cxx")


def is_xindy_command(tokens: list[str]) -> bool:
    """命令是否为 xindy / texindy（允许第一个 token 带路径）。

    取 basename 时按 ``/`` 和 ``\\`` 两种分隔符切分：POSIX 的 ``Path`` 不把
    反斜杠当分隔符，Windows 路径 ``C:\\tex\\bin\\xindy.exe`` 会被整体当成文件名，
    于是跨平台跑单测时判定失败。产物只在 Windows 上用到反斜杠路径，但判定函数
    本身应当与宿主平台无关。
    """
    if not tokens:
        return False
    basename = tokens[0].replace("\\", "/").rsplit("/", 1)[-1]
    return Path(basename).stem.lower() in _XINDY_TOOLS


def xindy_fallback_workdirs() -> list[Path]:
    """xindy 的 Windows 兜底工作目录候选（按优先级）。

    xindy.pl 在 Windows 上把启动表达式写进**当前目录**的临时文件，再交给
    ``xindy-lisp.exe`` 载入；部分目录（本机实测：项目目录、含空格/深层路径、
    含 ``.tmp`` 段）在载入这一步会报 ``Win32 error 267 (ERROR_DIRECTORY)``，
    换到 ``%SystemRoot%\\Temp`` 并把文件参数改成绝对路径就能正常产出。

    这里给出候选目录，由调用方逐个重试：先试用户临时目录下的专用子目录
    （有写权限、路径短），再退回系统临时目录。目录不可用时直接跳过。
    """
    if os.name != "nt":
        return []
    candidates: list[Path] = []
    temp = os.environ.get("TEMP") or os.environ.get("TMP")
    if temp:
        candidates.append(Path(temp) / "pytexmk-xindy")
    for env_name in ("SystemRoot", "windir"):
        root = os.environ.get(env_name)
        if root:
            candidates.append(Path(root) / "Temp")
    usable: list[Path] = []
    for candidate in candidates:
        if candidate in usable:
            continue
        with contextlib.suppress(OSError):
            candidate.mkdir(parents=True, exist_ok=True)
        if candidate.is_dir() and is_dir_writable(candidate):
            usable.append(candidate)
    return usable


def xindy_perl_command(tokens: list[str]) -> list[str] | None:
    """用 ``perl xindy.pl`` 复刻同一条 xindy 命令，绕开 MiKTeX 启动器。

    MiKTeX 的 ``xindy.exe`` 只是个启动器，启动时先打开
    ``<texmfs>/data/miktex/log/xindy.log``；该路径不可写时（受限令牌、只读
    安装目录）启动器直接放弃，xindy 根本没跑起来，只留下
    ``log4cxx ... 720005``。脚本 ``xindy.pl`` 本身没有这个前置动作，直接用
    系统 perl 调它就能跳过这段。找不到 ``perl`` 或 ``xindy.pl`` 时返回 None。
    """
    if not tokens or not is_xindy_command(tokens):
        return None
    executable = shutil.which(tokens[0])
    if not executable:
        return None
    # .../texmfs/install/miktex/bin/x64/xindy.exe -> .../texmfs/install
    install = Path(executable).resolve().parents[3]
    script = install / "scripts" / "xindy" / "xindy.pl"
    perl = shutil.which("perl")
    if not perl or not script.is_file():
        return None
    return [perl, str(script), *tokens[1:]]


def absolutize_xindy_tokens(tokens: list[str], base: Path) -> list[str]:
    """把 xindy 命令里的相对文件参数改成相对 ``base`` 的绝对路径。

    只认 ``-M/-t/-o/-x/-i/-s`` 这几个取文件路径的选项，``-L english``、
    ``-I xindy``、``-C utf8`` 这类值不是路径，原样保留；末尾的输入文件若在
    ``base`` 下真实存在，也一并改成绝对路径。
    """
    result: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _XINDY_FILE_OPTIONS and index + 1 < len(tokens):
            value = Path(tokens[index + 1])
            result.extend([token, str(value if value.is_absolute() else base / value)])
            index += 2
            continue
        result.append(token)
        index += 1
    if result:
        last = result[-1]
        if not last.startswith("-") and not Path(last).is_absolute():
            candidate = base / last
            if candidate.exists():
                result[-1] = str(candidate)
    return result
