"""构建参数指纹：复用判定与状态落盘共用同一口径。

本模块只依赖标准库，不依赖编译模型或 CLI：``build_key`` 是纯函数，
``DEFAULT_MAX_EXTRA_COMPILATIONS`` 是轮次预算的唯一默认值。
"""

import hashlib
import json

#: 额外编译轮次的安全上限默认值。每轮编译都通过计划里的局部值传入，
#: 不在模块级保存可变状态。
DEFAULT_MAX_EXTRA_COMPILATIONS = 8


def build_key(options: dict) -> str:
    """构建参数指纹：任何一项变化都必须让"源未变可跳过"失效。"""
    payload = json.dumps(options, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
