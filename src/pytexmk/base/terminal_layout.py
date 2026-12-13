"""终端版式宽度与显示列数计算（不依赖 Rich）。"""

import shutil
import unicodedata

#: 终端版式宽度：横幅、分隔线、面板统一按这个宽度排版
total_len = 78

#: 日志正文的最大显示宽度；窄终端跟随终端，避免在窄窗口里反复折行。
LOG_LINE_WIDTH = 100

#: 日志折行宽度下限：终端比 40 列更窄时不再跟随，避免硬折行后被终端二次折断。
MIN_LOG_LINE_WIDTH = 40


def get_text_len(text: str) -> int:
    """按终端显示宽度计算字符串长度（东亚宽字符算 2 列）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1 for ch in text)


def default_log_width() -> int:
    """日志正文折行宽度：上限 ``LOG_LINE_WIDTH``，窄终端跟随，下限 ``MIN_LOG_LINE_WIDTH``。"""
    columns = shutil.get_terminal_size((LOG_LINE_WIDTH, 24)).columns
    return max(MIN_LOG_LINE_WIDTH, min(LOG_LINE_WIDTH, columns))
