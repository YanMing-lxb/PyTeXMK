"""终端输出通道：Console 单例、可切换流、显示宽度度量与日志配置。

合并自原 ``ui_theme`` 与 ``logger_config``：两者共用同一个 Console 流，
"流被谁切走"本来是一件事，拆在两个模块里只会让切换点分散。
"""

import logging
import shutil
import sys
import unicodedata

from rich.console import Console
from rich.logging import RichHandler
from rich.text import Text
from rich.theme import Theme

from pytexmk.base.i18n import set_language

_ = set_language("logger_config")

#: 终端版式宽度：横幅、分隔线、面板统一按这个宽度排版
total_len = 78


def get_text_len(text: str) -> int:
    """按终端显示宽度计算字符串长度（东亚宽字符算 2 列）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1 for ch in text)


custom_theme = Theme(
    {
        "success": "bold green",
        "warning": "bold yellow",
        "error": "bold red",
        "info": "bold blue",
        "status": "bold cyan",
        "time": "bold magenta",
    }
)


class _SwappableStream:
    """rich Console 只持有一个流引用；``--json`` 时要整体切到 stderr。

    ``Console`` 在构造时就固定了 ``file``，事后给 ``console.file`` 赋值没有 setter，
    所以这里包一层代理：所有模块共享同一个 ``console``，切目标只改代理内部引用。

    没有显式切换时按 ``sys.stdout`` **动态**解析：rich 原本就是写时取 ``sys.stdout``，
    若在导入期就钉住真实流，``contextlib.redirect_stdout`` / pytest ``capsys`` 之类
    重定向会全部失效（rich 输出跑到原始终端，调用方拿不到）。
    """

    def __init__(self, override=None):
        self._override = override

    @property
    def _target(self):
        return self._override if self._override is not None else sys.stdout

    def switch_to(self, target) -> None:
        self._override = target

    def restore(self) -> None:
        """回到“跟随 ``sys.stdout``”的默认状态。"""
        self._override = None

    def write(self, text) -> None:
        self._target.write(text)

    def flush(self) -> None:
        self._target.flush()

    def isatty(self) -> bool:
        return bool(getattr(self._target, "isatty", lambda: False)())

    def fileno(self) -> int:
        return self._target.fileno()

    @property
    def encoding(self) -> str:
        return getattr(self._target, "encoding", "utf-8") or "utf-8"

    @property
    def errors(self) -> str:
        return getattr(self._target, "errors", "strict") or "strict"

    def close(self) -> None:  # rich 退出时可能调用，代理本身不能关掉真实流
        return None


console_stream = _SwappableStream()
console = Console(theme=custom_theme, legacy_windows=False, file=console_stream)

# curated 分段面板专用通道：批次子项目/投稿包静默原始 chatter 时，面板阶段头、
# 逐轮行与后处理块仍要实时落到真实 stdout；独立代理不被 ``suppressed_output``
# 切到 devnull。缺省同样跟随 ``sys.stdout``，capsys / redirect_stdout 可捕获。
presenter_stream = _SwappableStream()
presenter = Console(theme=custom_theme, legacy_windows=False, file=presenter_stream)


#: 日志正文的最大显示宽度。终端更窄时跟随终端，避免在窄窗口里反复折行。
LOG_LINE_WIDTH = 100

#: 级别列宽 + 一个空格：``ERROR    `` / ``WARNING  `` 都是 9 列，
#: 续行按同样的宽度缩进，长警告与错误的首列才能对齐。
_LEVEL_PREFIX_WIDTH = 9


def _default_log_width() -> int:
    """终端比 100 列更窄时跟随终端，避免硬折行后被终端二次折断。"""
    columns = shutil.get_terminal_size((LOG_LINE_WIDTH, 24)).columns
    return max(40, min(LOG_LINE_WIDTH, columns))


class AlignedRichHandler(RichHandler):
    """把日志按固定宽度折行，并让续行与正文首列对齐。

    RichHandler 默认把整条消息塞进一个 ``expand`` 表格，宽度由终端决定：
    宽终端里长警告会拖出上百列，窄终端里续行又贴在最左侧。这里改为先按
    ``width - 9`` 折行，再给首行加级别前缀、续行加 9 个空格，保证两种终端
    下都是同一套版式。
    """

    def __init__(self, *, width: int | None = None, **kwargs) -> None:
        width = width or _default_log_width()
        kwargs.setdefault("markup", True)
        kwargs.setdefault("show_path", False)
        kwargs.setdefault("show_time", False)
        console = Console(
            theme=custom_theme,
            file=console_stream,
            width=width,
            highlight=False,
        )
        super().__init__(console=console, **kwargs)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
            if record.exc_info:
                if not record.exc_text:
                    record.exc_text = self.formatException(record.exc_info)
                message = f"{message}\n{record.exc_text}"
            renderable = self.render_message(record, message)
            body = renderable if isinstance(renderable, Text) else Text(str(renderable))
            prefix = self.get_level_text(record)
            prefix.append(" ")

            lines = body.wrap(
                self.console,
                max(1, self.console.width - _LEVEL_PREFIX_WIDTH),
            )
            for index, line in enumerate(lines):
                output = Text()
                if index == 0:
                    output.append_text(prefix)
                else:
                    output.append(" " * _LEVEL_PREFIX_WIDTH)
                line.rstrip()
                output.append_text(line)
                self.console.print(output, no_wrap=True, overflow="crop")
        except Exception:
            self.handleError(record)


def attach_pytexlogs_handlers_to_pytexmk_logger() -> None:
    """让独立库 ``pytexlogs`` 的日志跟随主程序的级别与输出通道（幂等）。

    0.5 的做法是把 pytexmk 的每个 handler 也挂到 pytexlogs 上，同时
    ``propagate`` 仍为 True：``basicConfig`` 已把 RichHandler 装在 root，
    于是每条库日志先经 pytexlogs 自己的 handler、再经 root 的同一个 handler，
    在 ``-vb`` 下打印两遍。这里改为**只对齐级别、清掉额外 handler**，让库日志
    统一经 root 输出一次。
    """
    ref_logger = logging.getLogger("pytexmk")
    remote_logger = logging.getLogger("pytexlogs")
    remote_logger.setLevel(ref_logger.level or logging.getLogger().level or logging.WARNING)
    remote_logger.propagate = True
    # 清掉此前（或库自身）挂上的 handler，避免与 root handler 重复输出
    for handler in list(remote_logger.handlers):
        remote_logger.removeHandler(handler)


# --------------------------------------------------------------------------------
# 定义日志记录器
# --------------------------------------------------------------------------------


def setup_logger(verbose):
    """
    配置并设置日志记录器。
    """
    FORMAT = "%(message)s"
    logger_name = "pytexmk"
    logger = logging.getLogger(logger_name)

    # 与 1.2.7 保持一致：-vb 只把级别抬到 INFO，不再升到 DEBUG。
    # 调试级的内部细节由 -vb 之外的手段（临时改代码/日志）查看，避免把
    # 正常使用中的输出淹掉。安静模式（-q/-nq）不参与这里的级别判定。
    level = logging.INFO if verbose else logging.WARNING

    # 避免重复添加 handler
    if logger.hasHandlers():
        # 但级别仍要按本次的 -vb 结论落一次：--watch 重入、测试里二次调用时
        # 早退会留下上一次的级别，导致 -vb 看起来没生效。
        logger.setLevel(level)
        logging.getLogger().setLevel(level)
        attach_pytexlogs_handlers_to_pytexmk_logger()
        return logger

    if verbose:
        print(_("启用 PyTeXMK 详细日志输出..."))

    handler = AlignedRichHandler(show_level=True, markup=True, show_path=False)
    handler.setFormatter(logging.Formatter(FORMAT))

    logging.basicConfig(level=level, format=FORMAT, datefmt="[%X]", handlers=[handler])
    logger.setLevel(level)

    attach_pytexlogs_handlers_to_pytexmk_logger()

    return logger
