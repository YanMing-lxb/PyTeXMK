"""终端版式宽度与显示列数计算（不依赖 Rich）。"""

import unicodedata

#: 终端版式宽度：横幅、分隔线、面板统一按这个宽度排版
total_len = 78


def get_text_len(text: str) -> int:
    """按终端显示宽度计算字符串长度（东亚宽字符算 2 列）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in {"W", "F"} else 1 for ch in text)
