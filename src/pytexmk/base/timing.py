"""纯计时逻辑：``Timed``、``time_count`` 与轮次序数。

耗时统计表的 Rich 排版在 ``cli.timing_view``；本模块不依赖任何终端库，core
可以安全地只 import 这里。
"""

import logging
import time
from typing import NamedTuple

from pytexmk.base.errors import PyTeXMKError
from pytexmk.base.i18n import set_language

logger = logging.getLogger(__name__)

_ = set_language("timing")


class Timed(NamedTuple):
    """time_count 的返回值：耗时（秒）、被调函数的返回值、异常（成功为 None）。

    ``seconds`` 始终是真实耗时：异常时不再返回半成品三元组，而是记录日志后
    向外抛出——否则调用方会把 ``None`` 当秒数参与 ``sum()``/格式化，最终以
    TypeError 掩盖真正的失败原因。
    """

    seconds: float
    value: object
    error: Exception | None


def time_count(fun, *args, **kwargs) -> Timed:
    """计时执行 ``fun``；异常照常上抛，只记一条错误日志。"""
    time_start = time.perf_counter()
    try:
        fun_return = fun(*args, **kwargs)
    except PyTeXMKError:
        # 业务退出（编译/索引失败）不是"函数出错"，旧实现里 SystemExit 也
        # 不经过这条日志；多打一行 ERROR 会污染契约输出。
        raise
    except Exception as e:
        logger.error(_("执行函数 %(args)s 时出错: ") % {"args": {fun.__name__}} + str(e))
        raise
    return Timed(round(time.perf_counter() - time_start, 4), fun_return, None)


def ordinal(n: int) -> str:
    """1 → 1st / 2 → 2nd / 11 → 11th（编译轮次序数）。"""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"
