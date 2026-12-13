"""跨目录共享的测试替身。

原先 ``_ok_validator`` 在四个测试文件里各写一份同构实现，签名与返回值完全一致；
这里收敛成一份，避免候选 ZIP 校验替身在不同文件里悄悄分叉。导入依赖
``tests/conftest.py`` 把 ``tests/`` 放进 ``sys.path``。
"""

from pytexmk.core.submission import EmValidation


def ok_validator(
    unpacked,
    project_name: str,
    engine: str,
    *,
    shell_escape=None,
    interaction=None,
    extra_args=(),
    max_extra=None,
    pdf_pages: int | None = None,
    **_ignored: object,
) -> EmValidation:
    """任何候选 ZIP 都判为通过，只把引擎名与可选页数带回给调用方。"""
    return EmValidation(ok=True, engine=engine, pdf_pages=pdf_pages, rounds=2)
