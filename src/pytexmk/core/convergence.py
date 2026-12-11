"""编译收敛策略：可推进维度、额外轮次与停止原因判断。"""

# 变更类维度：只有这些维度非零，才代表"再编译一次可能改变结果"。
# log 维度只是警告信号，它本身无法被继续编译消除，因此不参与推进判断。
ACTIONABLE_DIMS = ("bib", "idx", "toc", "aux", "out")


def has_actionable_work(dims: dict[str, int]) -> bool:
    """是否还存在"继续编译可能改变结果"的维度。"""
    return any(dims.get(key, -1) > 0 for key in ACTIONABLE_DIMS)


def extra_round_allowed(
    stop_reason: str,
    next_extra: int,
    tools_pending: bool,
    current_times: int,
    max_extra: int,
) -> bool:
    """收敛循环是否还允许再编一轮。"""
    if stop_reason:
        return False
    if (current_times - 1) >= max_extra:
        return False
    return next_extra > 0 or tools_pending


def first_round_stop_reason(dims: dict[str, int], tools_pending: bool) -> str:
    """首轮能否直接判定 ``stable``。"""
    if has_actionable_work(dims) or tools_pending:
        return ""
    return "stable"


def convergence_stop_reason(
    dims: dict[str, int],
    seen_fingerprints: list[str],
    current_fingerprint: str,
    signals: dict[str, list[str]] | None = None,
) -> str:
    """判断是否应当停止 while 收敛，返回停止原因（空串表示继续编译）。"""
    if current_fingerprint in seen_fingerprints:
        previous = seen_fingerprints[-1] if seen_fingerprints else None
        return "fixed_point" if current_fingerprint == previous else "cycle"

    if not has_actionable_work(dims):
        return "stable"

    if dims.get("log", -1) > 0 and signals is not None:
        transient = signals.get("transient") or []
        permanent = signals.get("permanent") or []
        # 只剩永久信号时，非零维度只是被它们拖着的"伪需求"
        if permanent and not transient:
            return "log_stalled"

    return ""
