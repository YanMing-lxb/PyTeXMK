"""外部命令的展示层：引号、相对路径、折行与打印。

只负责“给人看”的命令排版，不负责执行；执行器在 :mod:`pytexmk.io.process`。
"""

from pathlib import Path

from pytexmk.base.i18n import set_language
from pytexmk.base.output import NULL_OUTPUT, OutputPort
from pytexmk.base.terminal_layout import get_text_len, total_len

_ = set_language("subprocess_runner")

#: “运行命令: ” 前缀。宽度按显示宽度算（中文按 2 格），见 pytexmk.timing.get_text_len。
_COMMAND_PREFIX = _("运行命令: ")

#: 需要加引号的字符：空白与双引号。加引号只是为了让“带空格的路径”在打印时一眼可辨，
#: 不承担任何 shell 转义职责（折行块仅供参考，不保证可粘贴执行）。
_NEED_QUOTE_CHARS = frozenset(' \t"')

def _quote_arg(arg) -> str:
    """给单个参数加引号（仅在需要时），让打印出来的命令不把路径切成两段。

    注意：这里只做**展示层**的加引号，不承担 shell 转义职责；折行块仅供阅读，
    不承诺可原样粘贴执行（见 ``format_command`` / ``wrap_command``）。
    """
    text = str(arg)
    if not text:
        return '""'
    if any(ch in _NEED_QUOTE_CHARS for ch in text):
        return '"' + text.replace('"', '\\"') + '"'
    return text


def _relative_to_cwd(value: str, cwd: Path) -> str:
    """把 cwd 之内的绝对路径缩成相对路径（只为打印省宽度，不改变实际执行参数）。"""
    if not value:
        return value
    try:
        path = Path(value)
    except OSError, ValueError:
        return value
    if not path.is_absolute():
        return value
    try:
        if path.is_relative_to(cwd):
            return path.relative_to(cwd).as_posix() or value
    except OSError, ValueError:
        return value
    return value


def shorten_command(command, cwd: Path) -> list[str]:
    """把 ``cwd`` 内的绝对路径参数改成相对形式，供“运行命令”展示。

    只做展示层缩写：``-output-directory=C:\\proj\\Auxiliary`` → ``-output-directory=Auxiliary``。
    相对路径只有在用户**在项目根目录**执行时与绝对路径等价，因此仅当实际运行目录
    就是当前目录时才启用（``cwd`` 与 ``Path.cwd()`` 一致），其余情况仍打印绝对路径。
    """
    try:
        if Path(cwd).resolve() != Path.cwd().resolve():
            return [str(part) for part in command]
    except OSError:
        return [str(part) for part in command]

    shortened: list[str] = []
    for part in command:
        text = str(part)
        if text.startswith("-") and "=" in text:
            # 形如 -output-directory=<path> / --dir=<path>：只缩右半边的路径
            flag, _, value = text.partition("=")
            shortened.append(f"{flag}={_relative_to_cwd(value, Path.cwd())}")
        else:
            shortened.append(_relative_to_cwd(text, Path.cwd()))
    return shortened


def format_command(command) -> str:
    """把 argv 列表拼成一条可读命令（只为展示，不做任何 shell 转义）。

    带空格或双引号的参数加双引号，避免“路径里的空格”把一条参数看成两个。
    """
    parts = [_quote_arg(part) for part in command]
    return " ".join(parts)


def _split_command(text: str) -> list[str]:
    """按空格切分命令，但保留双引号内部的空格（引号本身留在分片里）。"""
    parts: list[str] = []
    buf: list[str] = []
    in_quote = False
    for ch in text:
        if ch == '"':
            in_quote = not in_quote
            buf.append(ch)
        elif ch == " " and not in_quote:
            if buf:
                parts.append("".join(buf))
                buf.clear()
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def _split_by_width(text: str, width: int) -> list[str]:
    """把一段文本按显示宽度切成若干片（超长参数专用的兜底手段）。

    优先在路径分隔符（``\\`` / ``/``）后断开，避免把目录名或中文词切成两半；
    找不到位置合适的断点时，才按显示宽度硬切。
    """
    chunks: list[str] = []
    buf: list[str] = []
    used = 0
    last_sep = -1
    for ch in text:
        char_width = get_text_len(ch)
        if buf and used + char_width > width:
            cut = len(buf)
            if last_sep > 0:
                head_width = sum(get_text_len(c) for c in buf[: last_sep + 1])
                if head_width >= width // 2:  # 断点太靠前就放弃，免得切出碎片行
                    cut = last_sep + 1
            chunks.append("".join(buf[:cut]))
            buf = buf[cut:]
            used = sum(get_text_len(c) for c in buf)
            last_sep = max((i for i, c in enumerate(buf) if c in "\\/"), default=-1)
        buf.append(ch)
        used += char_width
        if ch in "\\/":
            last_sep = len(buf) - 1
    if buf:
        chunks.append("".join(buf))
    return chunks


def wrap_command(text: str, width: int, indent: str) -> list[str]:
    """按显示宽度把命令折行，保证每行不超过 ``width`` 列。

    优先在参数之间断行；只有某个参数本身就超过可用宽度时（例如跨盘/深层绝对路径），
    才按显示宽度把该参数切成几片——折行块只用于阅读和对齐，不承诺可粘贴执行。
    ``indent`` 的宽度即首行前缀宽度，因此首行拼上前缀后同样不超过 ``width``。

    返回的行里，首行不带缩进（调用方自己拼接前缀），其余行已带 ``indent``。
    """
    parts = _split_command(text)
    if not parts:
        return [text]

    indent_width = get_text_len(indent)
    room = max(width - indent_width, 1)
    rows: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current} {part}" if current else part
        if get_text_len(candidate) <= room:
            current = candidate
            continue
        if current:
            rows.append(current)
            current = ""
        for chunk in _split_by_width(part, room):
            if current:
                rows.append(current)
            current = chunk
    if current:
        rows.append(current)
    return [rows[0]] + [indent + row for row in rows[1:]]


def print_command(
    command, cwd: Path | None = None, *, output: OutputPort | None = None
) -> None:
    """打印本次运行命令：按 ``total_len`` 对齐折行，每行都不超过横幅宽度。

    折行块仅供阅读定位用（例如复制到日志里讨论），不保证可原样粘贴执行。
    ``cwd`` 为本条命令的实际工作目录：仅当它就是当前目录时，才把参数里的绝对路径
    缩成相对路径（否则打印出来的相对路径在别处不可用，宁可保持绝对路径）。
    """
    out = output or NULL_OUTPUT
    display = shorten_command(command, cwd or Path.cwd())
    text = format_command(display)
    rows = wrap_command(text, total_len, " " * get_text_len(_COMMAND_PREFIX))

    out.command(_COMMAND_PREFIX, rows)
